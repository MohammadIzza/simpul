"""Router data desa, profil risiko keterisolasian, dan rute evakuasi (`/api/desa`)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.db import get_pool
from app.graf import graph_engine

router = APIRouter(prefix="/api/desa", tags=["Desa"])


@router.get("")
async def list_desa(
    q: str | None = Query(default=None, description="Pencarian nama desa/kecamatan"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            if q:
                pattern = f"%{q.strip()}%"
                await cur.execute(
                    """
                    SELECT
                        desa_id, nama, kecamatan, kabupaten, provinsi,
                        populasi, luas_km2, kepadatan_jiwa_km2, simpul_terdekat,
                        jarak_faskes_m, jarak_evakuasi_m, jarak_gunung_m, kode_gunung_terdekat,
                        indeks_keterisolasian, skor_risiko,
                        ST_X(COALESCE(centroid, ST_PointOnSurface(geom))) AS lon,
                        ST_Y(COALESCE(centroid, ST_PointOnSurface(geom))) AS lat
                    FROM simpul.desa
                    WHERE nama ILIKE %s OR kecamatan ILIKE %s
                    ORDER BY skor_risiko DESC, populasi DESC
                    LIMIT %s OFFSET %s;
                    """,
                    (pattern, pattern, limit, offset),
                )
            else:
                await cur.execute(
                    """
                    SELECT
                        desa_id, nama, kecamatan, kabupaten, provinsi,
                        populasi, luas_km2, kepadatan_jiwa_km2, simpul_terdekat,
                        jarak_faskes_m, jarak_evakuasi_m, jarak_gunung_m, kode_gunung_terdekat,
                        indeks_keterisolasian, skor_risiko,
                        ST_X(COALESCE(centroid, ST_PointOnSurface(geom))) AS lon,
                        ST_Y(COALESCE(centroid, ST_PointOnSurface(geom))) AS lat
                    FROM simpul.desa
                    ORDER BY skor_risiko DESC, populasi DESC
                    LIMIT %s OFFSET %s;
                    """,
                    (limit, offset),
                )
            rows = await cur.fetchall()
    return {"total": len(rows), "items": [dict(r) for r in rows]}


@router.get("/{desa_id}")
async def detail_desa(desa_id: str):
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT
                    desa_id, nama, kecamatan, kabupaten, provinsi,
                    populasi, luas_km2, kepadatan_jiwa_km2, simpul_terdekat,
                    jarak_faskes_m, jarak_evakuasi_m, jarak_gunung_m, kode_gunung_terdekat,
                    indeks_keterisolasian, skor_risiko,
                    ST_X(COALESCE(centroid, ST_PointOnSurface(geom))) AS lon,
                    ST_Y(COALESCE(centroid, ST_PointOnSurface(geom))) AS lat,
                    ST_AsGeoJSON(geom)::jsonb AS geometry
                FROM simpul.desa
                WHERE desa_id = %s;
                """,
                (desa_id,),
            )
            desa = await cur.fetchone()
            if not desa:
                raise HTTPException(status_code=404, detail=f"Desa '{desa_id}' tidak ditemukan.")

            await cur.execute(
                """
                SELECT fasilitas_id, nama, kategori, subkategori, kapasitas
                FROM simpul.fasilitas
                WHERE desa_id = %s
                ORDER BY kategori, nama;
                """,
                (desa_id,),
            )
            fasilitas = await cur.fetchall()

    rute = None
    if desa.get("simpul_terdekat") is not None:
        rute = graph_engine.shortest_evacuation_route(int(desa["simpul_terdekat"]))

    return {
        **dict(desa),
        "fasilitas": [dict(f) for f in fasilitas],
        "rute_evakuasi_terdekat": rute,
    }


@router.get("/{desa_id}/rute-evakuasi")
async def rute_evakuasi_desa(
    desa_id: str,
    blokir_ruas: str | None = Query(default=None, description="Daftar ruas_id dipisah koma yang diblokir"),
):
    village = graph_engine.villages.get(desa_id)
    if village is None or village.simpul_terdekat is None:
        raise HTTPException(status_code=404, detail=f"Desa '{desa_id}' atau simpul jalannya tidak ditemukan.")

    blocked: list[int] = []
    if blokir_ruas:
        try:
            blocked = [int(x.strip()) for x in blokir_ruas.split(",") if x.strip()]
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Parameter blokir_ruas harus berupa angka dipisah koma.") from exc

    rute = graph_engine.shortest_evacuation_route(village.simpul_terdekat, blocked_ruas_ids=blocked)
    if rute is None:
        return {
            "desa_id": desa_id,
            "nama": village.nama,
            "terisolasi": True,
            "rute": None,
        }
    return {
        "desa_id": desa_id,
        "nama": village.nama,
        "terisolasi": False,
        "rute": rute,
    }
