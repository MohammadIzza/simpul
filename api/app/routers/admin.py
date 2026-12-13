"""Router operasional & administrasi internal (`/api/admin`)."""

from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.db import cache_delete, get_pool
from app.graf import graph_engine
from app.magma_client import MagmaClient
from app.scheduler import scheduler_status
from app.settings import get_settings

router = APIRouter(prefix="/api/admin", tags=["Admin"])


def verify_admin_key(x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> None:
    expected = get_settings().admin_api_key
    if not x_admin_key or not secrets.compare_digest(x_admin_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Kunci admin (X-Admin-Key) tidak valid atau tidak disertakan.",
        )


@router.get("/status", dependencies=[Depends(verify_admin_key)])
async def admin_status():
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE expires_at > NOW()) AS aktif FROM simpul.cache_api;")
            cache_stat = await cur.fetchone()
            await cur.execute("SELECT provider, expires_at, diperbarui_pada FROM simpul.token_magma;")
            tokens = await cur.fetchall()

    return {
        "graf": graph_engine.stats(),
        "scheduler": scheduler_status(),
        "cache_api": dict(cache_stat) if cache_stat else {},
        "token_magma": [dict(t) for t in tokens],
    }


@router.post("/sync-magma", dependencies=[Depends(verify_admin_key)])
async def trigger_sync_magma():
    client = MagmaClient(get_settings())
    return await client.sync_to_postgis()


@router.post("/reload-graf", dependencies=[Depends(verify_admin_key)])
async def trigger_reload_graf():
    stats = await graph_engine.load_from_db(get_pool())
    return {"status": "reloaded", "graf": stats}


@router.delete("/cache", dependencies=[Depends(verify_admin_key)])
async def clear_api_cache(prefix: str | None = None):
    deleted = await cache_delete(prefix=prefix)
    return {"status": "cleared", "deleted_entries": deleted, "prefix": prefix}
