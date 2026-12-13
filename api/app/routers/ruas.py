"""Router ruas jaringan jalan & profil kerentanan (`/api/ruas`)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.db import get_pool
from app.graf import graph_engine

router = APIRouter(prefix="/api/ruas", tags=["Ruas Jalan"])


@router.get("")
async def list_ruas(
    kelas_kerentanan: str | None = Query(default=None, pattern="^(rendah|sedang|tinggi|kritis)$"),
    hanya_jembatan_kritis: bool = Query(default=False),
    q: str | None = Query(default=None, description="Cari nama ruas jalan"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    conditions: list[str] = []
    params: list[object] = []

    if kelas_kerentanan:
        conditions.append("kelas_kerentanan = %s")
        params.append(kelas_kerentanan)
    if hanya_jembatan_kritis:
        conditions.append("is_jembatan_kritis = TRUE")
    if q:
        conditions.append("nama ILIKE %s")
        params.append(f"%{q.strip()}%")

    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    params.extend([limit, offset])

    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                f"""
                SELECT
                    ruas_id, osm_id, u_node, v_node, nama, kelas_jalan,
                    panjang_m, kecepatan_kmj, waktu_tempuh_detik, satu_arah,
                    jembatan, permukaan, is_jembatan_kritis, betweenness_centrality,
                    desa_terdampak, jiwa_terisolasi, fasilitas_terdampak,
                    delta_jarak_rata_m, jarak_gunung_m, kode_gunung_terdekat,
                    skor_kerentanan, kelas_kerentanan,
                    ST_X(ST_LineInterpolatePoint(geom, 0.5)) AS mid_lon,
                    ST_Y(ST_LineInterpolatePoint(geom, 0.5)) AS mid_lat
                FROM simpul.ruas_jalan
                {where_sql}
                ORDER BY skor_kerentanan DESC, jiwa_terisolasi DESC
                LIMIT %s OFFSET %s;
                """,
                params,
            )
            rows = await cur.fetchall()
    return {"total": len(rows), "items": [dict(r) for r in rows]}


@router.get("/{ruas_id}")
async def detail_ruas(ruas_id: int):
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT
                    ruas_id, osm_id, u_node, v_node, nama, kelas_jalan,
                    panjang_m, kecepatan_kmj, waktu_tempuh_detik, satu_arah,
                    jembatan, permukaan, is_jembatan_kritis, betweenness_centrality,
                    desa_terdampak, jiwa_terisolasi, fasilitas_terdampak,
                    delta_jarak_rata_m, jarak_gunung_m, kode_gunung_terdekat,
                    skor_kerentanan, kelas_kerentanan,
                    ST_AsGeoJSON(geom)::jsonb AS geometry
                FROM simpul.ruas_jalan
                WHERE ruas_id = %s;
                """,
                (ruas_id,),
            )
            row = await cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Ruas jalan #{ruas_id} tidak ditemukan.")

    pratinjau_simulasi = graph_engine.simulate_disruption([ruas_id]) if graph_engine.is_loaded else None
    return {
        **dict(row),
        "simulasi_tunggal": pratinjau_simulasi,
    }
