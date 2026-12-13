"""
ETL Tahap 01: Ekstraksi & Pemodelan Graf Jaringan Jalan OpenStreetMap -> PostGIS.

Sumber prioritas:
1. Berkas lokal OSM PBF (OSM_PBF_FILE) dipotong ke AOI_BBOX menggunakan `osmium extract`
   lalu diekstrak menjadi simpul & ruas menggunakan `pyrosm`.
2. Jika berkas PBF tidak ditemukan dan flag ALLOW_OSMNX_FALLBACK=1, unduh graf jalan
   menggunakan `osmnx.graph_from_bbox` (khusus tahap persiapan offline).

Semua geometri disimpan pada skema `simpul` dengan SRID EPSG:4326.
"""

from __future__ import annotations

import logging
import os
import subprocess
import tempfile
from pathlib import Path

import geopandas as gpd
import networkx as nx
import osmnx as ox
import psycopg
from pyrosm import OSM
from shapely.geometry import LineString, Point
from sqlalchemy import create_engine, text

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [ETL-01] %(levelname)s %(message)s",
)
logger = logging.getLogger("etl.01_osm_graf")

KECEPATAN_DEFAULT_KMJ: dict[str, float] = {
    "motorway": 80.0,
    "trunk": 60.0,
    "primary": 50.0,
    "secondary": 45.0,
    "tertiary": 35.0,
    "residential": 25.0,
    "unclassified": 30.0,
    "living_street": 15.0,
    "service": 20.0,
}


def parse_bbox(raw: str) -> tuple[float, float, float, float]:
    parts = [float(x.strip()) for x in raw.split(",")]
    if len(parts) != 4:
        raise ValueError(f"Format AOI_BBOX tidak valid (harus 4 angka): {raw}")
    min_lon, min_lat, max_lon, max_lat = parts
    if min_lon >= max_lon or min_lat >= max_lat:
        raise ValueError(f"Koordinat AOI_BBOX terbalik: {raw}")
    return min_lon, min_lat, max_lon, max_lat


def clip_pbf_with_osmium(pbf_path: Path, bbox: tuple[float, float, float, float], out_path: Path) -> Path:
    bbox_str = f"{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]}"
    cmd = [
        "osmium",
        "extract",
        "--bbox",
        bbox_str,
        "--strategy=complete_ways",
        "--overwrite",
        "-o",
        str(out_path),
        str(pbf_path),
    ]
    logger.info("Memotong berkas OSM PBF ke AOI menggunakan osmium-tool: %s", bbox_str)
    subprocess.run(cmd, check=True)
    return out_path


def _clean_str(val: object, default: str) -> str:
    if val is None or (isinstance(val, float) and val != val):
        return default
    if isinstance(val, (list, tuple)):
        return str(val[0]) if val else default
    text_val = str(val).strip()
    return text_val if text_val else default


def _is_bridge(val: object) -> bool:
    if val is None or (isinstance(val, float) and val != val):
        return False
    return str(val).strip().lower() not in {"", "no", "false", "0", "none"}


def _is_oneway(val: object) -> bool:
    if val is None or (isinstance(val, float) and val != val):
        return False
    return str(val).strip().lower() in {"yes", "true", "1", "-1"}


def extract_from_pyrosm(pbf_path: Path, bbox: tuple[float, float, float, float]) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    with tempfile.TemporaryDirectory(prefix="simpul_osmium_") as tmpdir:
        clipped_pbf = Path(tmpdir) / "clipped.osm.pbf"
        try:
            source_pbf = clip_pbf_with_osmium(pbf_path, bbox, clipped_pbf)
        except Exception as exc:
            logger.warning("osmium extract gagal (%s), membaca PBF langsung dengan bounding_box pyrosm.", exc)
            source_pbf = pbf_path

        osm = OSM(str(source_pbf), bounding_box=list(bbox))
        nodes, edges = osm.get_network(nodes=True, network_type="driving")

    if nodes is None or edges is None or len(nodes) == 0 or len(edges) == 0:
        raise RuntimeError("Pyrosm tidak menemukan jaringan jalan pada area AOI yang diberikan.")

    nodes = nodes.to_crs(epsg=4326)
    edges = edges.to_crs(epsg=4326)

    nodes_out = gpd.GeoDataFrame(
        {
            "node_id": nodes["id"].astype("int64"),
            "osm_id": nodes["id"].astype("int64"),
            "geom": nodes.geometry,
        },
        geometry="geom",
        crs="EPSG:4326",
    ).drop_duplicates(subset=["node_id"])

    edges_metric = edges.to_crs(epsg=3857)
    lengths_m = edges_metric.geometry.length.fillna(0.0)

    kelas = edges["highway"].apply(lambda x: _clean_str(x, "unclassified").split("_link")[0])
    kecepatan = kelas.map(lambda k: KECEPATAN_DEFAULT_KMJ.get(k, 30.0))
    waktu_detik = (lengths_m / (kecepatan * 1000.0 / 3600.0)).clip(lower=1.0)

    edges_out = gpd.GeoDataFrame(
        {
            "ruas_id": range(1, len(edges) + 1),
            "osm_id": edges["id"].fillna(0).astype("int64") if "id" in edges.columns else 0,
            "u_node": edges["u"].astype("int64"),
            "v_node": edges["v"].astype("int64"),
            "nama": edges["name"].apply(lambda x: _clean_str(x, "Jalan Tanpa Nama"))
            if "name" in edges.columns
            else "Jalan Tanpa Nama",
            "kelas_jalan": kelas,
            "panjang_m": lengths_m.round(2),
            "kecepatan_kmj": kecepatan,
            "waktu_tempuh_detik": waktu_detik.round(2),
            "satu_arah": edges["oneway"].apply(_is_oneway) if "oneway" in edges.columns else False,
            "jembatan": edges["bridge"].apply(_is_bridge) if "bridge" in edges.columns else False,
            "permukaan": edges["surface"].apply(lambda x: _clean_str(x, "asphalt"))
            if "surface" in edges.columns
            else "asphalt",
            "geom": edges.geometry.apply(
                lambda g: g if isinstance(g, LineString) else LineString(list(g.geoms[0].coords))
            ),
        },
        geometry="geom",
        crs="EPSG:4326",
    )
    return nodes_out, edges_out


def extract_from_osmnx(bbox: tuple[float, float, float, float]) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    min_lon, min_lat, max_lon, max_lat = bbox
    logger.info("Mengunduh graf jalan via OSMnx untuk bbox=%s", bbox)
    G = ox.graph_from_bbox(bbox=(min_lon, min_lat, max_lon, max_lat), network_type="drive", simplify=True)
    nodes_gdf, edges_gdf = ox.graph_to_gdfs(G, nodes=True, edges=True)
    nodes_gdf = nodes_gdf.reset_index().to_crs(epsg=4326)
    edges_gdf = edges_gdf.reset_index().to_crs(epsg=4326)

    nodes_out = gpd.GeoDataFrame(
        {
            "node_id": nodes_gdf["osmid"].astype("int64"),
            "osm_id": nodes_gdf["osmid"].astype("int64"),
            "geom": nodes_gdf.geometry.apply(lambda g: g if isinstance(g, Point) else g.centroid),
        },
        geometry="geom",
        crs="EPSG:4326",
    ).drop_duplicates(subset=["node_id"])

    lengths_m = edges_gdf["length"].fillna(0.0) if "length" in edges_gdf.columns else edges_gdf.to_crs(epsg=3857).length
    kelas = edges_gdf["highway"].apply(lambda x: _clean_str(x, "unclassified").split("_link")[0])
    kecepatan = kelas.map(lambda k: KECEPATAN_DEFAULT_KMJ.get(k, 30.0))
    waktu_detik = (lengths_m / (kecepatan * 1000.0 / 3600.0)).clip(lower=1.0)

    edges_out = gpd.GeoDataFrame(
        {
            "ruas_id": range(1, len(edges_gdf) + 1),
            "osm_id": edges_gdf["osmid"].apply(lambda x: int(x[0]) if isinstance(x, list) else int(x)),
            "u_node": edges_gdf["u"].astype("int64"),
            "v_node": edges_gdf["v"].astype("int64"),
            "nama": edges_gdf["name"].apply(lambda x: _clean_str(x, "Jalan Tanpa Nama"))
            if "name" in edges_gdf.columns
            else "Jalan Tanpa Nama",
            "kelas_jalan": kelas,
            "panjang_m": lengths_m.round(2),
            "kecepatan_kmj": kecepatan,
            "waktu_tempuh_detik": waktu_detik.round(2),
            "satu_arah": edges_gdf["oneway"].apply(_is_oneway) if "oneway" in edges_gdf.columns else False,
            "jembatan": edges_gdf["bridge"].apply(_is_bridge) if "bridge" in edges_gdf.columns else False,
            "permukaan": "asphalt",
            "geom": edges_gdf.geometry,
        },
        geometry="geom",
        crs="EPSG:4326",
    )
    return nodes_out, edges_out


def compute_node_degrees(nodes_gdf: gpd.GeoDataFrame, edges_gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    G = nx.Graph()
    for row in edges_gdf[["u_node", "v_node"]].itertuples(index=False):
        G.add_edge(int(row.u_node), int(row.v_node))
    degrees = dict(G.degree())
    nodes_gdf = nodes_gdf.copy()
    nodes_gdf["derajat"] = nodes_gdf["node_id"].map(lambda nid: int(degrees.get(int(nid), 0)))
    return nodes_gdf


def write_to_postgis(
    pg_dsn: str,
    db_url: str,
    nodes_gdf: gpd.GeoDataFrame,
    edges_gdf: gpd.GeoDataFrame,
    bbox: tuple[float, float, float, float],
    aoi_name: str,
) -> None:
    valid_nodes = set(nodes_gdf["node_id"].tolist())
    edges_gdf = edges_gdf[edges_gdf["u_node"].isin(valid_nodes) & edges_gdf["v_node"].isin(valid_nodes)].copy()
    nodes_gdf = compute_node_degrees(nodes_gdf, edges_gdf)

    logger.info("Menulis %d simpul dan %d ruas ke PostGIS skema `simpul`...", len(nodes_gdf), len(edges_gdf))
    with psycopg.connect(pg_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE simpul.desa SET simpul_terdekat = NULL;")
            cur.execute("UPDATE simpul.fasilitas SET simpul_terdekat = NULL;")
            cur.execute("TRUNCATE TABLE simpul.ruas_jalan, simpul.simpul_jalan RESTART IDENTITY CASCADE;")
        conn.commit()

    engine = create_engine(db_url)
    nodes_gdf[["node_id", "osm_id", "derajat", "geom"]].to_postgis(
        "simpul_jalan",
        engine,
        schema="simpul",
        if_exists="append",
        index=False,
    )
    edges_gdf[
        [
            "ruas_id",
            "osm_id",
            "u_node",
            "v_node",
            "nama",
            "kelas_jalan",
            "panjang_m",
            "kecepatan_kmj",
            "waktu_tempuh_detik",
            "satu_arah",
            "jembatan",
            "permukaan",
            "geom",
        ]
    ].to_postgis(
        "ruas_jalan",
        engine,
        schema="simpul",
        if_exists="append",
        index=False,
    )

    min_lon, min_lat, max_lon, max_lat = bbox
    center_lon = (min_lon + max_lon) / 2.0
    center_lat = (min_lat + max_lat) / 2.0

    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO simpul.metadata_aoi (
                    id, nama, deskripsi, bbox, center_lon, center_lat, default_zoom, sumber_osm, diperbarui_pada
                ) VALUES (
                    1, :nama, :deskripsi,
                    ST_MakeEnvelope(:min_lon, :min_lat, :max_lon, :max_lat, 4326),
                    :center_lon, :center_lat, 11.5, 'OpenStreetMap (ETL 01)', NOW()
                )
                ON CONFLICT (id) DO UPDATE SET
                    nama = EXCLUDED.nama,
                    bbox = EXCLUDED.bbox,
                    center_lon = EXCLUDED.center_lon,
                    center_lat = EXCLUDED.center_lat,
                    sumber_osm = EXCLUDED.sumber_osm,
                    diperbarui_pada = NOW();
                """
            ),
            {
                "nama": aoi_name,
                "deskripsi": f"Graf jaringan jalan OSM pada AOI {aoi_name}",
                "min_lon": min_lon,
                "min_lat": min_lat,
                "max_lon": max_lon,
                "max_lat": max_lat,
                "center_lon": center_lon,
                "center_lat": center_lat,
            },
        )
    logger.info("ETL Tahap 01 selesai dengan sukses.")


def main() -> None:
    bbox = parse_bbox(os.getenv("AOI_BBOX", "110.20,-7.82,110.60,-7.45"))
    aoi_name = os.getenv("AOI_NAME", "Kawasan Gunung Merapi - Sleman")
    pbf_path = Path(os.getenv("OSM_PBF_FILE", "/data/aoi.osm.pbf"))
    allow_osmnx = os.getenv("ALLOW_OSMNX_FALLBACK", "0") == "1"
    db_url = os.environ["DATABASE_URL"]
    pg_dsn = os.environ["PG_DSN"]

    if pbf_path.exists():
        logger.info("Memproses berkas OSM PBF lokal: %s", pbf_path)
        nodes_gdf, edges_gdf = extract_from_pyrosm(pbf_path, bbox)
    elif allow_osmnx:
        nodes_gdf, edges_gdf = extract_from_osmnx(bbox)
    else:
        logger.warning(
            "Berkas OSM PBF %s tidak ditemukan dan ALLOW_OSMNX_FALLBACK!=1. "
            "Melewati pemuatan OSM (mempertahankan data yang sudah ada di PostGIS).",
            pbf_path,
        )
        return

    write_to_postgis(pg_dsn, db_url, nodes_gdf, edges_gdf, bbox, aoi_name)


if __name__ == "__main__":
    main()
