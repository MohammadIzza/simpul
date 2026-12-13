"""Manajemen koneksi pool PostgreSQL + PostGIS (`psycopg[binary,pool]`) dan cache tabel PostgreSQL."""

from __future__ import annotations

import hashlib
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


def kunci_cache(endpoint: str, params: dict[str, Any] | None = None) -> str:
    """sha256(endpoint + params terurut)."""
    body = endpoint + "|" + orjson.dumps(params or {}, option=orjson.OPT_SORT_KEYS).decode()
    return hashlib.sha256(body.encode()).hexdigest()


async def cache_ambil(endpoint: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Ambil cache yang masih boleh ditampilkan (belum melewati basi_maks), dengan flag `segar`."""
    async with get_pool().connection() as conn, conn.cursor() as cur:
        await cur.execute(
            """
            SELECT body, status_http, diambil_pada, segar_sampai, basi_maks,
                   (segar_sampai > NOW()) AS segar
            FROM simpul.cache_api
            WHERE cache_key = %s AND basi_maks > NOW();
            """,
            (kunci_cache(endpoint, params),),
        )
        return await cur.fetchone()


async def cache_simpan(
    endpoint: str,
    params: dict[str, Any] | None,
    body: Any,
    *,
    status_http: int = 200,
    segar_s: int,
    basi_s: int,
) -> None:
    sekarang = datetime.now(timezone.utc)
    normalized = orjson.loads(orjson.dumps(body))
    async with get_pool().connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO simpul.cache_api
                    (cache_key, endpoint, params, status_http, body, diambil_pada, segar_sampai, basi_maks)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (cache_key) DO UPDATE SET
                    status_http = EXCLUDED.status_http, body = EXCLUDED.body,
                    diambil_pada = EXCLUDED.diambil_pada, segar_sampai = EXCLUDED.segar_sampai,
                    basi_maks = EXCLUDED.basi_maks;
                """,
                (
                    kunci_cache(endpoint, params), endpoint, Jsonb(params or {}), status_http, Jsonb(normalized),
                    sekarang, sekarang + timedelta(seconds=segar_s), sekarang + timedelta(seconds=basi_s),
                ),
            )
        await conn.commit()


async def cache_hapus(endpoint: str | None = None) -> int:
    async with get_pool().connection() as conn:
        async with conn.cursor() as cur:
            if endpoint:
                await cur.execute("DELETE FROM simpul.cache_api WHERE endpoint = %s;", (endpoint,))
            else:
                await cur.execute("DELETE FROM simpul.cache_api;")
            n = cur.rowcount or 0
        await conn.commit()
    return n


async def cache_purge_expired() -> int:
    async with get_pool().connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("DELETE FROM simpul.cache_api WHERE basi_maks <= NOW();")
            n = cur.rowcount or 0
        await conn.commit()
    return n
