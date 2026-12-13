"""Penjadwal tugas berkala berbasis APScheduler (`apscheduler>=3.11.3,<4`)."""

from __future__ import annotations

import logging
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.db import cache_purge_expired
from app.magma_client import MagmaClient
from app.settings import Settings

logger = logging.getLogger("simpul.scheduler")

_scheduler: AsyncIOScheduler | None = None


async def _job_sync_magma(settings: Settings) -> None:
    try:
        client = MagmaClient(settings)
        result = await client.sync_to_postgis()
        logger.info("Tugas terjadwal sync MAGMA selesai: %s", result)
    except Exception as exc:
        logger.exception("Kesalahan saat sinkronisasi MAGMA terjadwal: %s", exc)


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
        name="Sinkronisasi Status Gunung Api MAGMA Indonesia",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        _job_purge_cache,
        trigger=IntervalTrigger(minutes=30),
        id="purge_expired_cache",
        name="Pembersihan Cache PostgreSQL Kedaluwarsa",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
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
