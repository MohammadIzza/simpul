"""Penjadwal tugas berkala berbasis APScheduler (`apscheduler>=3.11.3,<4`)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.db import cache_purge_expired
from app.analisis import perbarui_bahaya_dan_skor, state
from app.magma_client import MagmaClient
from app.settings import Settings

logger = logging.getLogger("simpul.scheduler")

_scheduler: AsyncIOScheduler | None = None


async def _job_sync_magma(settings: Settings) -> None:
    try:
        client = MagmaClient(settings)
        result = await client.sync_to_postgis()
        logger.info("Tugas terjadwal sync MAGMA selesai: %s", result)
        # Status gunung di AOI berubah → perbarui zona radius, paparan bahaya, dan skor
        if result.get("baru") and await gunung_aoi_berubah(result.get("kode_baru") or []):
            await perbarui_bahaya_dan_skor()
    except Exception as exc:
        logger.exception("Kesalahan saat sinkronisasi MAGMA terjadwal: %s", exc)


async def gunung_aoi_berubah(kode_baru: list[str]) -> bool:
    if not state.prioritas:
        return False
    from app.db import get_pool

    async with get_pool().connection() as conn, conn.cursor() as cur:
        await cur.execute("SELECT 1 FROM simpul.aoi WHERE kode_gunung = ANY(%s) LIMIT 1;", (kode_baru,))
        return await cur.fetchone() is not None


async def _job_purge_cache() -> None:
    try:
        removed = await cache_purge_expired()
        if removed:
            logger.info("Membersihkan %d entri kedaluwarsa di `simpul.cache_api`.", removed)
    except Exception as exc:
        logger.warning("Gagal membersihkan cache kedaluwarsa: %s", exc)


def start_scheduler(settings: Settings) -> AsyncIOScheduler:
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    scheduler = AsyncIOScheduler(timezone="Asia/Jakarta")
    scheduler.add_job(
        _job_sync_magma,
        trigger=IntervalTrigger(minutes=max(settings.magma_sync_interval_minutes, 1)),
        args=[settings],
        id="sync_magma_gunung_api",
        # Jalan sekali saat start; token tersimpan di DB dipakai ulang (tanpa login baru)
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=10),
        name="Sinkronisasi Status Gunung Api MAGMA Indonesia",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=120,  # muat graf (~50 s) bisa menunda event loop saat start
    )
    scheduler.add_job(
        _job_purge_cache,
        trigger=IntervalTrigger(minutes=30),
        id="purge_expired_cache",
        name="Pembersihan Cache PostgreSQL Kedaluwarsa",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=120,  # muat graf (~50 s) bisa menunda event loop saat start
    )
    scheduler.start()
    _scheduler = scheduler
    logger.info(
        "APScheduler aktif (sync MAGMA setiap %d menit).",
        settings.magma_sync_interval_minutes,
    )
    return scheduler


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        logger.info("APScheduler dihentikan.")


def scheduler_status() -> dict[str, Any]:
    if _scheduler is None:
        return {"running": False, "jobs": []}
    jobs = [
        {
            "id": job.id,
            "name": job.name,
            "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None,
        }
        for job in _scheduler.get_jobs()
    ]
    return {"running": _scheduler.running, "jobs": jobs}
