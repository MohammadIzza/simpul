"""Router metadata wilayah kajian & ringkasan dataset (`/api/meta`)."""

from __future__ import annotations

from fastapi import APIRouter

from app.db import get_pool
from app.graf import graph_engine
from app.settings import get_settings

router = APIRouter(prefix="/api", tags=["Metadata"])


@router.get("/meta")
async def get_meta():
    settings = get_settings()
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT
                    nama,
                    deskripsi,
                    center_lon,
                    center_lat,
                    default_zoom,
                    sumber_osm,
                    sumber_populasi,
                    diperbarui_pada,
                    ARRAY[ST_XMin(bbox), ST_YMin(bbox), ST_XMax(bbox), ST_YMax(bbox)] AS bbox
                FROM simpul.metadata_aoi
                WHERE id = 1;
                """
            )
            aoi = await cur.fetchone()

            await cur.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM simpul.ruas_jalan) AS jumlah_ruas,
                    (SELECT COUNT(*) FROM simpul.ruas_jalan WHERE is_jembatan_kritis) AS jumlah_jembatan_kritis,
                    (SELECT COUNT(*) FROM simpul.ruas_jalan WHERE kelas_kerentanan = 'kritis') AS ruas_kritis,
                    (SELECT COUNT(*) FROM simpul.desa) AS jumlah_desa,
                    (SELECT COALESCE(SUM(populasi), 0) FROM simpul.desa) AS total_populasi,
                    (SELECT COUNT(*) FROM simpul.fasilitas) AS jumlah_fasilitas,
                    (SELECT COUNT(*) FROM simpul.gunung_api) AS jumlah_gunung_api,
                    (SELECT COUNT(*) FROM simpul.gunung_api WHERE level_aktivitas >= 3) AS gunung_siaga_awas;
                """
            )
            ringkasan = await cur.fetchone()

    return {
        "aplikasi": "SIMPUL",
        "versi": settings.app_version,
        "srid": "EPSG:4326",
        "basemap_pmtiles": "/basemap/aoi.pmtiles",
        "aoi": dict(aoi) if aoi else None,
        "ringkasan": dict(ringkasan) if ringkasan else {},
        "graf_memori": graph_engine.stats(),
    }
