"""Router simulasi keterputusan jaringan jalan secara real-time (`/api/simulasi`)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from app.db import get_pool
from app.graf import graph_engine

router = APIRouter(prefix="/api/simulasi", tags=["Simulasi Keterputusan"])


class SimulasiKeterputusanRequest(BaseModel):
    ruas_ids: list[int] = Field(..., min_length=1, max_length=200, description="Daftar ID ruas jalan yang diputus")
    target_mode: Literal["evakuasi", "faskes"] = Field(default="evakuasi")
    nama_skenario: str | None = Field(default=None, max_length=160)
    simpan_log: bool = Field(default=False)


class SimulasiRadiusGunungRequest(BaseModel):
    kode_gunung: str = Field(..., min_length=2, max_length=16)
    radius_km: float | None = Field(default=None, gt=0.1, le=50.0)
    target_mode: Literal["evakuasi", "faskes"] = Field(default="evakuasi")
    simpan_log: bool = Field(default=False)


async def _log_simulation(nama_skenario: str | None, ruas_ids: list[int], ringkasan: dict) -> str:
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO simpul.log_simulasi (nama_skenario, ruas_terputus, ringkasan)
                VALUES (%s, %s, %s)
                RETURNING simulasi_id::text;
                """,
                (nama_skenario or "Skenario Keterputusan", ruas_ids, Jsonb(ringkasan)),
            )
            row = await cur.fetchone()
        await conn.commit()
    return str(row["simulasi_id"])


@router.post("/keterputusan")
async def simulasi_keterputusan(payload: SimulasiKeterputusanRequest):
    if not graph_engine.is_loaded:
        raise HTTPException(status_code=503, detail="Graf jaringan jalan belum dimuat di memori.")

    hasil = graph_engine.simulate_disruption(payload.ruas_ids, target_mode=payload.target_mode)
    if not hasil["ruas_terputus"]:
        raise HTTPException(
            status_code=404,
            detail=f"Tidak ada ruas_id yang valid dari daftar: {payload.ruas_ids}",
        )

    simulasi_id = None
    if payload.simpan_log:
        simulasi_id = await _log_simulation(
            payload.nama_skenario,
            [r["ruas_id"] for r in hasil["ruas_terputus"]],
            hasil["ringkasan"],
        )

    return {"simulasi_id": simulasi_id, **hasil}


@router.post("/radius-gunung")
async def simulasi_radius_gunung(payload: SimulasiRadiusGunungRequest):
    if not graph_engine.is_loaded:
        raise HTTPException(status_code=503, detail="Graf jaringan jalan belum dimuat di memori.")

    kode = payload.kode_gunung.strip().upper()
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT kode_gunung, nama, level_aktivitas, status_aktivitas, radius_bahaya_km,
                       ST_X(geom) AS lon, ST_Y(geom) AS lat
                FROM simpul.gunung_api
                WHERE kode_gunung = %s;
                """,
                (kode,),
            )
            gunung = await cur.fetchone()

    if not gunung:
        raise HTTPException(status_code=404, detail=f"Gunung api '{kode}' tidak ditemukan.")

    radius_km = float(payload.radius_km or gunung["radius_bahaya_km"])
    ruas_terdampak = graph_engine.find_edges_within_radius(
        lon=float(gunung["lon"]),
        lat=float(gunung["lat"]),
        radius_km=radius_km,
    )
    hasil = graph_engine.simulate_disruption(ruas_terdampak, target_mode=payload.target_mode)

    simulasi_id = None
    if payload.simpan_log and ruas_terdampak:
        simulasi_id = await _log_simulation(
            f"Radius Bahaya {gunung['nama']} ({radius_km} km)",
            ruas_terdampak,
            hasil["ringkasan"],
        )

    return {
        "simulasi_id": simulasi_id,
        "gunung_api": dict(gunung),
        "radius_simulasi_km": radius_km,
        **hasil,
    }


@router.get("/riwayat")
async def riwayat_simulasi(limit: int = Query(default=20, ge=1, le=100)):
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT simulasi_id::text, nama_skenario, ruas_terputus, ringkasan, dibuat_pada
                FROM simpul.log_simulasi
                ORDER BY dibuat_pada DESC
                LIMIT %s;
                """,
                (limit,),
            )
            rows = await cur.fetchall()
    return {"total": len(rows), "items": [dict(r) for r in rows]}
