"""Manajemen koneksi pool PostgreSQL + PostGIS (`psycopg[binary,pool]`) dan cache tabel PostgreSQL."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import orjson
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from app.settings import Settings

logger = logging.getLogger("simpul.db")

_pool: AsyncConnectionPool | None = None


async def init_pool(settings: Settings) -> AsyncConnectionPool:
    global _pool
    if _pool is not None:
        return _pool

    _pool = AsyncConnectionPool(
        conninfo=settings.database_url,
        min_size=settings.db_pool_min_size,
        max_size=settings.db_pool_max_size,
        kwargs={"row_factory": dict_row},
        open=False,
    )
    await _pool.open(wait=True, timeout=30.0)
    logger.info("Pool koneksi PostGIS terbuka (min=%d, max=%d).", settings.db_pool_min_size, settings.db_pool_max_size)
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None
        logger.info("Pool koneksi PostGIS ditutup.")


def get_pool() -> AsyncConnectionPool:
    if _pool is None:
        raise RuntimeError("Pool basis data belum diinisialisasi.")
    return _pool


async def check_db_health() -> dict[str, Any]:
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT current_database() AS db, PostGIS_Version() AS postgis_version, NOW() AS server_time;")
            row = await cur.fetchone()
    return dict(row) if row else {}


async def cache_get(cache_key: str) -> dict[str, Any] | None:
    """Membaca payload cache aktif dari tabel `simpul.cache_api` (pengganti Redis)."""
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT payload, etag, expires_at, diperbarui_pada
                FROM simpul.cache_api
                WHERE cache_key = %s
                  AND expires_at > NOW();
                """,
                (cache_key,),
            )
            row = await cur.fetchone()
    return dict(row) if row else None


async def cache_set(
    cache_key: str,
    payload: Any,
    ttl_seconds: int,
    etag: str | None = None,
) -> None:
    """Menyimpan respons API pada `simpul.cache_api` menggunakan PostgreSQL JSONB."""
    pool = get_pool()
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=max(ttl_seconds, 1))
    # Pastikan serialisasi tipe datetime/UUID bersih via orjson
    normalized = orjson.loads(orjson.dumps(payload))
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO simpul.cache_api (cache_key, payload, etag, expires_at, diperbarui_pada)
                VALUES (%s, %s, %s, %s, NOW())
                ON CONFLICT (cache_key) DO UPDATE SET
                    payload = EXCLUDED.payload,
                    etag = EXCLUDED.etag,
                    expires_at = EXCLUDED.expires_at,
                    diperbarui_pada = NOW();
                """,
                (cache_key, Jsonb(normalized), etag, expires_at),
            )
        await conn.commit()


async def cache_delete(prefix: str | None = None) -> int:
    """Menghapus cache pada `simpul.cache_api` (seluruhnya atau berdasarkan awalan kunci)."""
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            if prefix:
                await cur.execute("DELETE FROM simpul.cache_api WHERE cache_key LIKE %s;", (f"{prefix}%",))
            else:
                await cur.execute("DELETE FROM simpul.cache_api;")
            deleted = cur.rowcount or 0
        await conn.commit()
    return deleted


async def cache_purge_expired() -> int:
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("DELETE FROM simpul.cache_api WHERE expires_at <= NOW();")
            deleted = cur.rowcount or 0
        await conn.commit()
    return deleted
