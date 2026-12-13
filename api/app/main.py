"""Titik masuk utama aplikasi FastAPI SIMPUL."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import ORJSONResponse

from app.db import close_pool, init_pool
from app.graf import graph_engine
from app.routers import (
    admin,
    desa,
    gunung_api,
    health,
    layers,
    meta,
    prioritas,
    ruas,
    simulasi,
    tiles,
)
from app.scheduler import start_scheduler, stop_scheduler
from app.settings import get_settings

settings = get_settings()

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
)
logger = logging.getLogger("simpul.main")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info("Menyalakan SIMPUL API v%s (env=%s)...", settings.app_version, settings.app_env)
    pool = await init_pool(settings)
    try:
        await graph_engine.load_from_db(pool)
    except Exception as exc:
        logger.exception("Gagal memuat graf jalan awal dari PostGIS: %s", exc)

    start_scheduler(settings)
    try:
        yield
    finally:
        stop_scheduler()
        await close_pool()
        logger.info("SIMPUL API berhenti dengan bersih.")


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description=(
        "Sistem Analisis Keterputusan Jaringan Jalan & Integrasi Data Gunung Api MAGMA Indonesia "
        "(100% Open-Source: PostGIS ST_AsMVT, NetworkX, MapLibre GL JS, Protomaps PMTiles)."
    ),
    default_response_class=ORJSONResponse,
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)

# Daftarkan seluruh router modular
app.include_router(health.router)
app.include_router(meta.router)
app.include_router(gunung_api.router)
app.include_router(layers.router)
app.include_router(tiles.router)
app.include_router(desa.router)
app.include_router(ruas.router)
app.include_router(simulasi.router)
app.include_router(prioritas.router)
app.include_router(admin.router)
