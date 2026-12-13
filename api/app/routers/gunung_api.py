"""Status gunung api MAGMA (dibaca dari cache PostGIS; tidak pernah meneruskan ke MAGMA)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Query

from app.db import get_pool
from app.respon import PENAFIAN, belum_siap, ok, tidak_ditemukan
from app.settings import get_settings

router = APIRouter(prefix="/api/gunung-api", tags=["Gunung Api MAGMA"])

SUMBER = {"sumber": "MAGMA Indonesia – PVMBG, Badan Geologi", "tautan_sumber": "https://magma.esdm.go.id"}

KOLOM = """
    s.kode_gunung AS kode, s.nama, s.status_mentah AS status, s.rekomendasi,
    s.waktu_pembaruan_magma, s.berlaku_sejak, s.diambil_pada, s.kabupaten, s.provinsi, s.elevasi_m,
    CASE WHEN s.geom IS NULL THEN NULL ELSE ARRAY[ST_X(s.geom), ST_Y(s.geom)] END AS koordinat,
    EXISTS (SELECT 1 FROM simpul.aoi a WHERE a.kode_gunung = s.kode_gunung) AS di_aoi
"""


async def _status_tarikan() -> tuple[datetime | None, bool]:
    """(waktu tarikan sukses terakhir, basi?). Basi bila tarikan terakhir lebih tua dari batas segar."""
    settings = get_settings()
    async with get_pool().connection() as conn, conn.cursor() as cur:
        await cur.execute("SELECT diambil_pada FROM simpul.cache_api WHERE endpoint = 'gunung_api_list';")
        row = await cur.fetchone()
    if not row:
        return None, True
    t = row["diambil_pada"]
    batas_segar = timedelta(seconds=settings.magma_cache_ttl_seconds + settings.magma_sync_interval_minutes * 60)
    return t, datetime.now(timezone.utc) - t > batas_segar


def _meta(tarikan: datetime | None, **extra: Any) -> dict[str, Any]:
    umur = round((datetime.now(timezone.utc) - tarikan).total_seconds()) if tarikan else None
    return {**SUMBER, "penafian": PENAFIAN, "umur_cache_s": umur, **extra}


@router.get("")
async def daftar(aoi_only: bool = Query(False, description="Hanya gunung yang menjadi pusat area kajian")):
    tarikan, basi = await _status_tarikan()
    batas = timedelta(seconds=get_settings().magma_basi_maks_seconds)
    if tarikan is None or datetime.now(timezone.utc) - tarikan > batas:
        raise belum_siap("Data MAGMA tidak tersedia (belum pernah ditarik atau lebih dari 24 jam). "
                         "Lihat https://magma.esdm.go.id")
    async with get_pool().connection() as conn, conn.cursor() as cur:
        await cur.execute(
            f"""
            SELECT {KOLOM} FROM simpul.v_status_terkini s
            {"WHERE s.kode_gunung IN (SELECT kode_gunung FROM simpul.aoi)" if aoi_only else ""}
            ORDER BY s.level_angka DESC NULLS LAST, s.nama;
            """
        )
        rows = await cur.fetchall()
    for r in rows:
        r["basi"] = basi
    return ok(rows, **_meta(tarikan, jumlah=len(rows)))


@router.get("/{kode}")
async def detail(kode: str):
    kode = kode.strip().upper()
    tarikan, basi = await _status_tarikan()
    async with get_pool().connection() as conn, conn.cursor() as cur:
        await cur.execute(f"SELECT {KOLOM} FROM simpul.v_status_terkini s WHERE s.kode_gunung = %s;", (kode,))
        row = await cur.fetchone()
        if not row:
            raise tidak_ditemukan(f"gunung '{kode}' tidak ada di data MAGMA")
        await cur.execute(
            """
            SELECT status_mentah AS status, rekomendasi, waktu_pembaruan_magma, berlaku_sejak, diambil_pada
            FROM simpul.gunung_api_status WHERE kode_gunung = %s
            ORDER BY waktu_pembaruan_magma DESC LIMIT 10;
            """,
            (kode,),
        )
        row["riwayat"] = await cur.fetchall()
    row["basi"] = basi
    return ok(row, **_meta(tarikan))

