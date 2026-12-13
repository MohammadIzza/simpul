"""Endpoint umum: /api/health, /api/meta, /api/layers, /tiles/{layer}/{z}/{x}/{y}.pbf."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Response

from app.analisis import state
from app.db import check_db_health, get_pool
from app.graf import AMBANG_WAKTU_S, JENIS_DEFAULT, JENIS_FASILITAS
from app.respon import PENAFIAN, PENAFIAN_SKOR, ok, tidak_ditemukan, tidak_valid
from app.scheduler import scheduler_status
from app.settings import get_settings
from app.skor import BOBOT_DEFAULT

router = APIRouter(tags=["Umum"])

LAYER_TILE = ("ruas", "desa", "zona", "fasilitas", "gunung")


async def umur_cache_magma_s() -> float | None:
    async with get_pool().connection() as conn, conn.cursor() as cur:
        await cur.execute("SELECT MAX(diambil_pada) AS t FROM simpul.cache_api WHERE endpoint = 'gunung_api_list';")
        row = await cur.fetchone()
    if not row or not row["t"]:
        return None
    return round((datetime.now(timezone.utc) - row["t"]).total_seconds())


@router.get("/api/health")
async def health():
    settings = get_settings()
    try:
        db = await check_db_health()
        db_ok = True
    except Exception as exc:  # noqa: BLE001
        db, db_ok = {"galat": str(exc)}, False
    data = {
        "status": "ok" if db_ok and state.graf.G.number_of_nodes() > 0 else ("degraded" if db_ok else "down"),
        "versi_api": settings.app_version,
        "db": {"terhubung": db_ok, **db},
        "graf": state.graf.stats(),
        "umur_cache_magma_s": await umur_cache_magma_s() if db_ok else None,
        "scheduler": scheduler_status(),
        "job_aktif": state.job_aktif(),
    }
    return Response(
        content=__import__("orjson").dumps(ok(data)),
        media_type="application/json",
        status_code=200 if db_ok else 503,
    )


@router.get("/api/meta")
async def meta():
    async with get_pool().connection() as conn, conn.cursor() as cur:
        await cur.execute(
            "SELECT nama, url_sumber, lisensi, versi, diunduh_pada, catatan FROM simpul.meta_dataset ORDER BY nama;"
        )
        dataset = await cur.fetchall()
        await cur.execute(
            """
            SELECT a.kode, a.nama, a.kode_gunung, a.kabupaten,
                   ST_XMin(e) AS xmin, ST_YMin(e) AS ymin, ST_XMax(e) AS xmax, ST_YMax(e) AS ymax,
                   (SELECT COUNT(*) FROM simpul.desa d WHERE d.kode_aoi = a.kode) AS jumlah_desa,
                   (SELECT COALESCE(SUM(penduduk), 0) FROM simpul.desa d WHERE d.kode_aoi = a.kode) AS penduduk
            FROM simpul.aoi a, LATERAL (SELECT a.geom::box2d::geometry AS e) b
            ORDER BY a.kode;
            """
        )
        aoi = await cur.fetchall()
        await cur.execute("SELECT MAX(dihitung_pada) AS t FROM simpul.ruas_dampak;")
        dihitung = (await cur.fetchone())["t"]
    for a in aoi:
        a["bbox"] = [a.pop("xmin"), a.pop("ymin"), a.pop("xmax"), a.pop("ymax")]
    return ok(
        {
            "aplikasi": "SIMPUL",
            "versi_graf": state.graf.versi_graf,
            "versi_analisis": dihitung.strftime("%Y%m%d%H%M%S") if dihitung else "0",
            "dihitung_pada": dihitung,
            "aoi": aoi,
            "dataset": dataset,
            "atribusi": [
                "© OpenStreetMap contributors (ODbL)",
                "Status gunung api: MAGMA Indonesia – PVMBG, Badan Geologi",
                "Batas desa: OCHA ROAP / BPS (COD-AB Indonesia, CC BY-IGO)",
                "Sebaran penduduk: WorldPop (CC BY 4.0)",
                "Basemap: Protomaps (data OSM)",
            ],
            "penafian": PENAFIAN,
            "penafian_skor": PENAFIAN_SKOR,
            "jenis_fasilitas": list(JENIS_FASILITAS),
            "jenis_faskes_default": list(JENIS_DEFAULT),
            "ambang_waktu_s": AMBANG_WAKTU_S,
            "bobot_default": BOBOT_DEFAULT,
        }
    )


@router.get("/api/layers")
async def layers():
    def tile(layer: str) -> str:
        return f"/tiles/{layer}/{{z}}/{{x}}/{{y}}.pbf"

    return ok(
        [
            {"id": "basemap", "jenis": "pmtiles", "url": ["/basemap/indonesia.pmtiles", "/basemap/aoi.pmtiles"]},
            {"id": "ruas", "jenis": "vector", "tiles": tile("ruas"), "source_layer": "ruas", "minzoom": 8,
             "gaya": {"warna_dari": "skor", "rentang": [0, 1]}},
            {"id": "desa", "jenis": "vector", "tiles": tile("desa"), "source_layer": "desa", "minzoom": 8},
            {"id": "zona", "jenis": "vector", "tiles": tile("zona"), "source_layer": "zona", "minzoom": 5},
            {"id": "fasilitas", "jenis": "vector", "tiles": tile("fasilitas"), "source_layer": "fasilitas", "minzoom": 9},
            {"id": "gunung", "jenis": "vector", "tiles": tile("gunung"), "source_layer": "gunung", "minzoom": 3},
        ]
    )


@router.get("/tiles/{layer}/{z}/{x}/{y}.pbf")
async def tile(layer: str, z: int, x: int, y: int):
    if layer not in LAYER_TILE:
        raise tidak_ditemukan(f"layer tile '{layer}' tidak dikenal; pilihan: {', '.join(LAYER_TILE)}")
    if not 0 <= z <= 22 or not (0 <= x < 2**z and 0 <= y < 2**z):
        raise tidak_valid("koordinat tile di luar jangkauan")
    async with get_pool().connection() as conn, conn.cursor() as cur:
        await cur.execute("SELECT simpul.generate_mvt(%s, %s, %s, %s) AS t;", (layer, z, x, y))
        row = await cur.fetchone()
    data = bytes(row["t"]) if row and row["t"] else b""
    # Isi tile hanya berubah setelah ETL/hitung ulang; layer zona & gunung ikut status MAGMA
    max_age = 300 if layer in ("zona", "gunung") else get_settings().tile_cache_max_age
    return Response(
        content=data,
        status_code=200 if data else 204,
        media_type="application/x-protobuf",
        headers={"Cache-Control": f"public, max-age={max_age}"},
    )
