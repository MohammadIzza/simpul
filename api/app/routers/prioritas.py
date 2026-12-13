"""Router pemeringkatan prioritas mitigasi ruas jalan dan desa rentan (`/api/prioritas`)."""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.db import get_pool

router = APIRouter(prefix="/api/prioritas", tags=["Prioritas Mitigasi"])


@router.get("/ruas")
async def prioritas_ruas(limit: int = Query(default=15, ge=1, le=100)):
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT
                    ruas_id, nama, kelas_jalan, panjang_m, jembatan, is_jembatan_kritis,
                    desa_terdampak, jiwa_terisolasi, fasilitas_terdampak, delta_jarak_rata_m,
                    jarak_gunung_m, kode_gunung_terdekat, skor_kerentanan, kelas_kerentanan,
                    ST_X(ST_LineInterpolatePoint(geom, 0.5)) AS mid_lon,
                    ST_Y(ST_LineInterpolatePoint(geom, 0.5)) AS mid_lat
                FROM simpul.ruas_jalan
                ORDER BY skor_kerentanan DESC, jiwa_terisolasi DESC, is_jembatan_kritis DESC
                LIMIT %s;
                """,
                (limit,),
            )
            rows = await cur.fetchall()
    return {"total": len(rows), "items": [dict(r) for r in rows]}


@router.get("/desa")
async def prioritas_desa(limit: int = Query(default=15, ge=1, le=100)):
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT
                    desa_id, nama, kecamatan, kabupaten, populasi,
                    jarak_evakuasi_m, jarak_faskes_m, jarak_gunung_m, kode_gunung_terdekat,
                    indeks_keterisolasian, skor_risiko,
                    ST_X(COALESCE(centroid, ST_PointOnSurface(geom))) AS lon,
                    ST_Y(COALESCE(centroid, ST_PointOnSurface(geom))) AS lat
                FROM simpul.desa
                ORDER BY skor_risiko DESC, populasi DESC
                LIMIT %s;
                """,
                (limit,),
            )
            rows = await cur.fetchall()
    return {"total": len(rows), "items": [dict(r) for r in rows]}


@router.get("/ringkasan")
async def ringkasan_prioritas():
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT
                    kelas_kerentanan,
                    COUNT(*) AS jumlah_ruas,
                    ROUND(SUM(panjang_m)::numeric / 1000.0, 2) AS total_panjang_km,
                    COALESCE(SUM(jiwa_terisolasi), 0) AS akumulasi_jiwa_terisolasi
                FROM simpul.ruas_jalan
                GROUP BY kelas_kerentanan
                ORDER BY
                    CASE kelas_kerentanan
                        WHEN 'kritis' THEN 1
                        WHEN 'tinggi' THEN 2
                        WHEN 'sedang' THEN 3
                        ELSE 4
                    END;
                """
            )
            distribusi = await cur.fetchall()

            await cur.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE skor_risiko >= 75) AS desa_risiko_kritis,
                    COUNT(*) FILTER (WHERE skor_risiko >= 50 AND skor_risiko < 75) AS desa_risiko_tinggi,
                    COALESCE(SUM(populasi) FILTER (WHERE skor_risiko >= 50), 0) AS jiwa_risiko_tinggi_kritis
                FROM simpul.desa;
                """
            )
            desa_stat = await cur.fetchone()

    return {
        "distribusi_kerentanan_ruas": [dict(r) for r in distribusi],
        "ringkasan_desa": dict(desa_stat) if desa_stat else {},
    }
