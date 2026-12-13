"""Router Mapbox Vector Tiles langsung dari PostGIS `ST_AsMVT` (`/tiles/{layer}/{z}/{x}/{y}.mvt`)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response

from app.db import get_pool
from app.settings import get_settings

router = APIRouter(prefix="/tiles", tags=["Vector Tiles"])

ALLOWED_LAYERS = frozenset({"ruas_jalan", "desa", "fasilitas", "gunung_api", "zona_bahaya"})


@router.get("/{layer}/{z}/{x}/{y}.mvt")
async def get_vector_tile(layer: str, z: int, x: int, y: int):
    if layer not in ALLOWED_LAYERS:
        raise HTTPException(
            status_code=404,
            detail=f"Layer tile '{layer}' tidak dikenal. Pilihan: {sorted(ALLOWED_LAYERS)}",
        )

    if z < 0 or z > 20:
        raise HTTPException(status_code=400, detail="Nilai zoom (z) harus antara 0 dan 20.")

    max_coord = (1 << z) - 1
    if x < 0 or x > max_coord or y < 0 or y > max_coord:
        raise HTTPException(status_code=400, detail="Koordinat tile (x, y) di luar jangkauan zoom.")

    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT simpul.generate_mvt(%s, %s, %s, %s) AS tile;",
                (layer, z, x, y),
            )
            row = await cur.fetchone()

    tile_bytes = bytes(row["tile"]) if row and row["tile"] else b""
    settings = get_settings()
    headers = {
        "Cache-Control": f"public, max-age={settings.tile_cache_max_age}",
        "X-Tile-Source": "PostGIS-ST_AsMVT",
    }

    if not tile_bytes:
        return Response(status_code=204, headers=headers)

    return Response(
        content=tile_bytes,
        media_type="application/vnd.mapbox-vector-tile",
        headers=headers,
    )
