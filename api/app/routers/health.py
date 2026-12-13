"""Router pemeriksaan kesehatan layanan SIMPUL (`/api/health`)."""

from __future__ import annotations

from fastapi import APIRouter, status
from fastapi.responses import ORJSONResponse

from app.db import check_db_health
from app.graf import graph_engine
from app.scheduler import scheduler_status
from app.settings import get_settings

router = APIRouter(prefix="/api", tags=["Health"])


@router.get("/health")
async def get_health():
    settings = get_settings()
    try:
        db_info = await check_db_health()
        db_ok = True
    except Exception as exc:
        db_info = {"error": str(exc)}
        db_ok = False

    payload = {
        "status": "ok" if db_ok else "degraded",
        "service": settings.app_name,
        "version": settings.app_version,
        "database": {"connected": db_ok, **db_info},
        "graf": graph_engine.stats(),
        "scheduler": scheduler_status(),
    }
    code = status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE
    return ORJSONResponse(content=payload, status_code=code)
