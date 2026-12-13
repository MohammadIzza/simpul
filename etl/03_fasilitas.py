"""
ETL Tahap 03: Ekstraksi & Pemetaan Fasilitas Kritis (Faskes, Evakuasi, Posko, Pendidikan, Logistik).

Sumber data:
1. Berkas GeoJSON/GPKG fasilitas lokal (`FASILITAS_GEOJSON_FILE`), jika tersedia.
2. POI dari berkas OSM PBF lokal (`OSM_PBF_FILE`) via `pyrosm.OSM.get_pois`.

Setiap fasilitas dikaitkan dengan `simpul.desa` (spatial join) dan `simpul.simpul_jalan` terdekat.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import geopandas as gpd
import pandas as pd
import psycopg
from pyrosm import OSM
from shapely.geometry import Point
from sqlalchemy import create_engine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [ETL-03] %(levelname)s %(message)s",
)
logger = logging.getLogger("etl.03_fasilitas")

AMENITY_TO_KATEGORI: dict[str, tuple[str, str]] = {
    "hospital": ("faskes", "rumah_sakit"),
    "clinic": ("faskes", "klinik"),
    "doctors": ("faskes", "puskesmas"),
    "pharmacy": ("faskes", "apotek"),
    "shelter": ("evakuasi", "barak_pengungsian"),
    "community_centre": ("evakuasi", "balai_evakuasi"),
    "school": ("pendidikan", "sekolah"),
    "college": ("pendidikan", "kampus"),
    "fire_station": ("posko", "damkar"),
    "police": ("posko", "polisi"),
    "townhall": ("posko", "kantor_desa"),
}


def load_from_geojson(path: Path) -> gpd.GeoDataFrame:
    gdf = gpd.read_file(path)
    if gdf.crs is None:
        gdf = gdf.set_crs(epsg=4326)
    else:
        gdf = gdf.to_crs(epsg=4326)

    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].copy()
    geom_points = gdf.geometry.apply(lambda g: g if isinstance(g, Point) else g.centroid)

    lower = {c.lower(): c for c in gdf.columns}
    nama = gdf[lower["nama"]].fillna("Fasilitas") if "nama" in lower else gdf.get("name", "Fasilitas")
    kategori = gdf[lower["kategori"]].fillna("posko") if "kategori" in lower else "posko"
    subkategori = gdf[lower["subkategori"]].fillna("umum") if "subkategori" in lower else "umum"
    kapasitas = gdf[lower["kapasitas"]].fillna(0).astype(int) if "kapasitas" in lower else 0

    return gpd.GeoDataFrame(
        {
            "osm_id": None,
            "nama": nama,
            "kategori": kategori.apply(
                lambda k: k if k in {"faskes", "evakuasi", "pendidikan", "posko", "logistik"} else "posko"
            ),
            "subkategori": subkategori,
            "kapasitas": kapasitas,
            "geom": geom_points,
        },
        geometry="geom",
        crs="EPSG:4326",
    )


def load_from_pbf(pbf_path: Path, bbox: list[float]) -> gpd.GeoDataFrame:
    logger.info("Mengekstrak POI fasilitas kritis dari OSM PBF: %s", pbf_path)
    osm = OSM(str(pbf_path), bounding_box=bbox)
    pois = osm.get_pois(custom_filter={"amenity": list(AMENITY_TO_KATEGORI.keys())})
    if pois is None or len(pois) == 0:
        return gpd.GeoDataFrame(columns=["osm_id", "nama", "kategori", "subkategori", "kapasitas", "geom"], crs="EPSG:4326")

    pois = pois.to_crs(epsg=4326)
    records = []
    for row in pois.itertuples(index=False):
        amenity = str(getattr(row, "amenity", "") or "").lower()
        if amenity not in AMENITY_TO_KATEGORI:
            continue
        kat, sub = AMENITY_TO_KATEGORI[amenity]
        geom = row.geometry if isinstance(row.geometry, Point) else row.geometry.centroid
        name = getattr(row, "name", None)
        if not name or (isinstance(name, float) and name != name):
            name = f"{sub.replace('_', ' ').title()}"
        records.append(
            {
                "osm_id": int(getattr(row, "id", 0) or 0) or None,
                "nama": str(name),
                "kategori": kat,
                "subkategori": sub,
                "kapasitas": 100 if kat in {"evakuasi", "faskes"} else None,
                "geom": geom,
            }
        )
    if not records:
        return gpd.GeoDataFrame(columns=["osm_id", "nama", "kategori", "subkategori", "kapasitas", "geom"], crs="EPSG:4326")
    return gpd.GeoDataFrame(records, geometry="geom", crs="EPSG:4326")


def link_facilities_in_postgis(pg_dsn: str) -> None:
    logger.info("Mengaitkan fasilitas ke desa dan simpul jalan terdekat...")
    with psycopg.connect(pg_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE simpul.fasilitas f
                SET desa_id = d.desa_id
                FROM simpul.desa d
                WHERE ST_Contains(d.geom, f.geom);
                """
            )
            cur.execute(
                """
                UPDATE simpul.fasilitas f
                SET simpul_terdekat = nearest.node_id
                FROM LATERAL (
                    SELECT s.node_id
                    FROM simpul.simpul_jalan s
                    ORDER BY s.geom <-> f.geom
                    LIMIT 1
                ) AS nearest;
                """
            )
            cur.execute(
                """
                UPDATE simpul.simpul_jalan s
                SET is_evakuasi = EXISTS (
                    SELECT 1 FROM simpul.fasilitas f
                    WHERE f.simpul_terdekat = s.node_id
                      AND f.kategori IN ('evakuasi', 'faskes', 'posko')
                );
                """
            )
        conn.commit()


def main() -> None:
    fasilitas_path = Path(os.getenv("FASILITAS_GEOJSON_FILE", "/data/fasilitas.geojson"))
    pbf_path = Path(os.getenv("OSM_PBF_FILE", "/data/aoi.osm.pbf"))
    bbox = [float(x.strip()) for x in os.getenv("AOI_BBOX", "110.20,-7.82,110.60,-7.45").split(",")]
    db_url = os.environ["DATABASE_URL"]
    pg_dsn = os.environ["PG_DSN"]

    frames: list[gpd.GeoDataFrame] = []
    if fasilitas_path.exists():
        logger.info("Memuat fasilitas dari berkas lokal: %s", fasilitas_path)
        frames.append(load_from_geojson(fasilitas_path))
    if pbf_path.exists():
        frames.append(load_from_pbf(pbf_path, bbox))

    if not frames:
        logger.warning("Tidak ada sumber fasilitas eksternal. Menyambungkan data fasilitas eksisting di PostGIS.")
        link_facilities_in_postgis(pg_dsn)
        return

    combined = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geom", crs="EPSG:4326")
    if len(combined) == 0:
        logger.warning("Ekstraksi fasilitas menghasilkan 0 baris; mempertahankan data eksisting.")
        link_facilities_in_postgis(pg_dsn)
        return

    logger.info("Menulis %d fasilitas kritis ke `simpul.fasilitas`...", len(combined))
    with psycopg.connect(pg_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE simpul.fasilitas RESTART IDENTITY CASCADE;")
        conn.commit()

    engine = create_engine(db_url)
    combined.to_postgis("fasilitas", engine, schema="simpul", if_exists="append", index=False)
    link_facilities_in_postgis(pg_dsn)
    logger.info("ETL Tahap 03 selesai dengan sukses.")


if __name__ == "__main__":
    main()
