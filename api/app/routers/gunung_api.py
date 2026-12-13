"""Router data Gunung Api terintegrasi MAGMA Indonesia (`/api/gunung-api`)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.db import get_pool

router = APIRouter(prefix="/api/gunung-api", tags=["Gunung Api MAGMA"])


@router.get("")
async def list_gunung_api(
    min_level: int = Query(default=1, ge=1, le=4, description="Filter tingkat aktivitas minimum (1-4)"),
):
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT
                    kode_gunung,
                    nama,
                    provinsi,
                    kabupaten,
                    elevasi_mdpl,
                    level_aktivitas,
                    status_aktivitas,
                    radius_bahaya_km,
                    rekomendasi,
                    laporan_terakhir,
                    waktu_laporan,
                    sumber,
                    diperbarui_pada,
                    ST_X(geom) AS lon,
                    ST_Y(geom) AS lat
                FROM simpul.gunung_api
                WHERE level_aktivitas >= %s
                ORDER BY level_aktivitas DESC, nama ASC;
                """,
                (min_level,),
            )
            rows = await cur.fetchall()
    return {"total": len(rows), "items": [dict(r) for r in rows]}


@router.get("/{kode_gunung}")
async def detail_gunung_api(kode_gunung: str):
    kode = kode_gunung.strip().upper()
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT
                    kode_gunung,
                    nama,
                    provinsi,
                    kabupaten,
                    elevasi_mdpl,
                    level_aktivitas,
                    status_aktivitas,
                    radius_bahaya_km,
                    rekomendasi,
                    laporan_terakhir,
                    waktu_laporan,
                    sumber,
                    diperbarui_pada,
                    ST_X(geom) AS lon,
                    ST_Y(geom) AS lat
                FROM simpul.gunung_api
                WHERE kode_gunung = %s;
                """,
                (kode,),
            )
            volcano = await cur.fetchone()
            if not volcano:
                raise HTTPException(status_code=404, detail=f"Gunung api '{kode}' tidak ditemukan.")

            # Hitung eksposur desa & ruas dalam radius bahaya gunung api
            radius_m = max(float(volcano["radius_bahaya_km"]), 1.0) * 1000.0
            await cur.execute(
                """
                SELECT
                    COUNT(*) AS ruas_dalam_radius,
                    COUNT(*) FILTER (WHERE is_jembatan_kritis) AS jembatan_kritis_dalam_radius
                FROM simpul.ruas_jalan r, simpul.gunung_api g
                WHERE g.kode_gunung = %s
                  AND ST_DWithin(r.geom::geography, g.geom::geography, %s);
                """,
                (kode, radius_m),
            )
            eksposur_ruas = await cur.fetchone()

            await cur.execute(
                """
                SELECT
                    COUNT(*) AS desa_dalam_radius,
                    COALESCE(SUM(d.populasi), 0) AS jiwa_dalam_radius
                FROM simpul.desa d, simpul.gunung_api g
                WHERE g.kode_gunung = %s
                  AND ST_DWithin(COALESCE(d.centroid, ST_PointOnSurface(d.geom))::geography, g.geom::geography, %s);
                """,
                (kode, radius_m),
            )
            eksposur_desa = await cur.fetchone()

    return {
        **dict(volcano),
        "eksposur_radius_bahaya": {
            "radius_km": volcano["radius_bahaya_km"],
            **(dict(eksposur_ruas) if eksposur_ruas else {}),
            **(dict(eksposur_desa) if eksposur_desa else {}),
        },
    }
