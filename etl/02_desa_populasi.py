"""
ETL Tahap 02: Pemuatan Batas Administrasi Desa & Agregasi Populasi WorldPop.

Membaca poligon desa (`DESA_GEOJSON_FILE`: GeoJSON/GPKG/SHP) dalam EPSG:4326,
menghitung jumlah penduduk per desa melalui zonal statistics raster WorldPop
(`WORLDPOP_TIF_FILE`) menggunakan `rasterio`, menghitung luas & kepadatan,
lalu menyambungkan setiap desa ke simpul jaringan jalan terdekat (`simpul_terdekat`).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import geopandas as gpd
import numpy as np
import psycopg
import rasterio
from rasterio.mask import mask as rasterio_mask
from shapely.geometry import MultiPolygon, Polygon, mapping
from sqlalchemy import create_engine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [ETL-02] %(levelname)s %(message)s",
)
logger = logging.getLogger("etl.02_desa_populasi")


def _to_multipolygon(geom):
    if isinstance(geom, MultiPolygon):
        return geom
    if isinstance(geom, Polygon):
        return MultiPolygon([geom])
    return geom


def _pick_column(gdf: gpd.GeoDataFrame, candidates: list[str], default: str = "") -> gpd.GeoSeries:
    lower_map = {c.lower(): c for c in gdf.columns}
    for cand in candidates:
        if cand.lower() in lower_map:
            return gdf[lower_map[cand.lower()]].fillna(default).astype(str)
    return gpd.GeoSeries([default] * len(gdf), index=gdf.index)


def estimate_population_from_worldpop(gdf: gpd.GeoDataFrame, tif_path: Path) -> list[int]:
    logger.info("Menghitung populasi per desa dari raster WorldPop: %s", tif_path)
    populations: list[int] = []
    with rasterio.open(tif_path) as src:
        gdf_proj = gdf.to_crs(src.crs) if src.crs and gdf.crs != src.crs else gdf
        nodata = src.nodata
        for geom in gdf_proj.geometry:
            if geom is None or geom.is_empty:
                populations.append(0)
                continue
            try:
                out_image, _ = rasterio_mask(src, [mapping(geom)], crop=True, filled=True)
                data = out_image[0].astype("float64")
                if nodata is not None:
                    data = np.where(data == nodata, 0.0, data)
                data = np.where(np.isfinite(data) & (data > 0), data, 0.0)
                populations.append(int(round(float(data.sum()))))
            except ValueError:
                # Poligon berada di luar cakupan raster
                populations.append(0)
    return populations


def snap_desa_to_road_nodes(pg_dsn: str) -> None:
    logger.info("Menghubungkan centroid desa ke simpul jalan terdekat (KNN PostGIS)...")
    with psycopg.connect(pg_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE simpul.desa d
                SET
                    centroid = ST_PointOnSurface(d.geom),
                    simpul_terdekat = nearest.node_id
                FROM LATERAL (
                    SELECT s.node_id
                    FROM simpul.simpul_jalan s
                    ORDER BY s.geom <-> ST_PointOnSurface(d.geom)
                    LIMIT 1
                ) AS nearest;
                """
            )
            cur.execute(
                """
                UPDATE simpul.desa d
                SET
                    kode_gunung_terdekat = g.kode_gunung,
                    jarak_gunung_m = ROUND(ST_Distance(d.centroid::geography, g.geom::geography)::numeric, 1)
                FROM LATERAL (
                    SELECT ga.kode_gunung, ga.geom
                    FROM simpul.gunung_api ga
                    ORDER BY ga.geom <-> d.centroid
                    LIMIT 1
                ) AS g
                WHERE d.centroid IS NOT NULL;
                """
            )
        conn.commit()


def main() -> None:
    desa_path = Path(os.getenv("DESA_GEOJSON_FILE", "/data/desa.geojson"))
    worldpop_path = Path(os.getenv("WORLDPOP_TIF_FILE", "/data/worldpop.tif"))
    db_url = os.environ["DATABASE_URL"]
    pg_dsn = os.environ["PG_DSN"]

    if not desa_path.exists():
        logger.warning(
            "Berkas batas desa %s tidak ditemukan. Melakukan snap simpul pada data desa yang sudah ada.",
            desa_path,
        )
        snap_desa_to_road_nodes(pg_dsn)
        return

    logger.info("Membaca poligon desa dari %s", desa_path)
    gdf = gpd.read_file(desa_path)
    if gdf.crs is None:
        gdf = gdf.set_crs(epsg=4326)
    else:
        gdf = gdf.to_crs(epsg=4326)

    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].copy()
    gdf["geom"] = gdf.geometry.apply(_to_multipolygon)

    areas_km2 = gdf.to_crs(epsg=3857).geometry.area / 1_000_000.0
    desa_ids = _pick_column(gdf, ["desa_id", "kode_desa", "iddesa", "bps_code", "id"])
    if (desa_ids == "").any():
        desa_ids = gpd.GeoSeries([f"DESA-{i + 1:05d}" for i in range(len(gdf))], index=gdf.index)

    nama = _pick_column(gdf, ["nama", "namobj", "wadmkd", "desa", "name"], default="Desa Tanpa Nama")
    kecamatan = _pick_column(gdf, ["kecamatan", "wadmkc"], default="")
    kabupaten = _pick_column(gdf, ["kabupaten", "wadmkk"], default="")
    provinsi = _pick_column(gdf, ["provinsi", "wadmpr"], default="")

    if worldpop_path.exists():
        populasi = estimate_population_from_worldpop(gdf, worldpop_path)
    else:
        pop_col = next((c for c in gdf.columns if c.lower() in {"populasi", "penduduk", "population", "jumlah_penduduk"}), None)
        if pop_col:
            populasi = gdf[pop_col].fillna(0).astype(int).clip(lower=0).tolist()
        else:
            logger.warning("WorldPop GeoTIFF & kolom populasi tidak ditemukan; populasi disetel 0.")
            populasi = [0] * len(gdf)

    kepadatan = [
        round(p / a, 2) if a > 0 else 0.0
        for p, a in zip(populasi, areas_km2)
    ]

    out_gdf = gpd.GeoDataFrame(
        {
            "desa_id": desa_ids,
            "nama": nama,
            "kecamatan": kecamatan,
            "kabupaten": kabupaten,
            "provinsi": provinsi,
            "populasi": populasi,
            "luas_km2": areas_km2.round(3),
            "kepadatan_jiwa_km2": kepadatan,
            "geom": gdf["geom"],
        },
        geometry="geom",
        crs="EPSG:4326",
    ).drop_duplicates(subset=["desa_id"])

    logger.info("Menyimpan %d desa ke tabel `simpul.desa`...", len(out_gdf))
    with psycopg.connect(pg_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE simpul.fasilitas SET desa_id = NULL;")
            cur.execute("TRUNCATE TABLE simpul.desa CASCADE;")
        conn.commit()

    engine = create_engine(db_url)
    out_gdf.to_postgis("desa", engine, schema="simpul", if_exists="append", index=False)
    snap_desa_to_road_nodes(pg_dsn)
    logger.info("ETL Tahap 02 selesai dengan sukses.")


if __name__ == "__main__":
    main()
