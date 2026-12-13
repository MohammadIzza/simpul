"""Titik masuk FastAPI SIMPUL."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.analisis import muat_graf
from app.db import close_pool, init_pool
from app.routers import analisis, gunung_api, spasial, umum
from app.scheduler import start_scheduler, stop_scheduler
from app.settings import get_settings

settings = get_settings()

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
)
# httpx/httpcore mencatat URL lengkap per request; URL login MAGMA memuat secret_key sebagai query parameter,
# jadi log tingkat INFO dari pustaka ini dimatikan agar kredensial tidak pernah tertulis ke log.
for _nama in ("httpx", "httpcore"):
    logging.getLogger(_nama).setLevel(logging.WARNING)
logger = logging.getLogger("simpul.main")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info("Menyalakan SIMPUL API v%s...", settings.app_version)
    await init_pool(settings)
    try:
        await muat_graf()
    except Exception:  # noqa: BLE001 — API tetap menyala; /api/health melaporkan graf belum siap
        logger.exception("Graf jalan belum bisa dimuat (ETL belum dijalankan?)")
    start_scheduler(settings)
    try:
        yield
    finally:
        stop_scheduler()
        await close_pool()


app = FastAPI(
    title="SIMPUL API",
    version=settings.app_version,
    description=(
        "Analisis keterputusan jaringan jalan dan prioritas mitigasi, terintegrasi status gunung api "
        "MAGMA Indonesia. Semua respons JSON memakai amplop {data, meta}."
    ),
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)

_KODE_GALAT = {400: "parameter_tidak_valid", 401: "tidak_berwenang", 404: "tidak_ditemukan", 503: "belum_siap"}


@app.exception_handler(StarletteHTTPException)
async def _galat_http(_req: Request, exc: StarletteHTTPException):
    error = getattr(exc, "error", None) or _KODE_GALAT.get(exc.status_code, "galat")
    body = {"error": error}
    if exc.detail and exc.detail != error:
        body["detail"] = exc.detail
    return JSONResponse(body, status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def _galat_validasi(_req: Request, exc: RequestValidationError):
    detail = "; ".join(f"{'.'.join(str(x) for x in e['loc'][1:])}: {e['msg']}" for e in exc.errors())
    return JSONResponse({"error": "parameter_tidak_valid", "detail": detail}, status_code=400)


app.include_router(umum.router)
app.include_router(gunung_api.router)
app.include_router(spasial.router)
app.include_router(analisis.router)
app.include_router(analisis.admin)
