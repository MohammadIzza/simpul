"""Data spasial: /api/fasilitas, /api/zona-bahaya, /api/desa, /api/ruas."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from app.analisis import state
from app.db import get_pool
from app.graf import JENIS_FASILITAS
from app.respon import ok, tidak_ditemukan, tidak_valid

router = APIRouter(prefix="/api", tags=["Data Spasial"])


def _fc(rows: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": r.pop("geometry"), "properties": r} for r in rows],
        **extra,
    }


def _bbox(bbox: str | None) -> list[float] | None:
    if not bbox:
        return None
    try:
        b = [float(x) for x in bbox.split(",")]
    except ValueError:
        raise tidak_valid("bbox harus 'minLon,minLat,maxLon,maxLat'") from None
    if len(b) != 4 or b[0] >= b[2] or b[1] >= b[3]:
        raise tidak_valid("bbox harus 'minLon,minLat,maxLon,maxLat'")
    return b


async def _rows(sql: str, params: Any = None) -> list[dict[str, Any]]:
    async with get_pool().connection() as conn, conn.cursor() as cur:
        await cur.execute(sql, params)
        return await cur.fetchall()


@router.get("/fasilitas")
async def fasilitas(
    jenis: list[str] | None = Query(None, description="Boleh diulang, mis. jenis=puskesmas&jenis=rumah_sakit"),
    bbox: str | None = Query(None, description="minLon,minLat,maxLon,maxLat"),
    limit: int = Query(5000, ge=1, le=20000),
):
    if jenis and any(j not in JENIS_FASILITAS for j in jenis):
        raise tidak_valid(f"jenis harus salah satu dari {', '.join(JENIS_FASILITAS)}")
    b = _bbox(bbox)
    rows = await _rows(
        """
        SELECT id, jenis, nama, bobot_kritis, osm_id, osm_tipe, ROUND(jarak_snap_m) AS jarak_snap_m,
               ST_AsGeoJSON(geom)::jsonb AS geometry
        FROM simpul.fasilitas
        WHERE (%(jenis)s::text[] IS NULL OR jenis = ANY(%(jenis)s))
          AND (%(b)s::float8[] IS NULL OR geom && ST_MakeEnvelope(%(b)s[1], %(b)s[2], %(b)s[3], %(b)s[4], 4326))
        ORDER BY bobot_kritis DESC, id LIMIT %(limit)s;
        """,
        {"jenis": jenis, "b": b, "limit": limit},
    )
    return ok(_fc(rows), jumlah=len(rows), sumber="OpenStreetMap (ODbL)")


@router.get("/zona-bahaya")
async def zona_bahaya(jenis: str | None = None, kode_gunung: str | None = None):
    rows = await _rows(
        """
        SELECT id, jenis, kode_gunung, tingkat, label, sumber, berlaku_sejak, diambil_pada,
               ST_AsGeoJSON(geom, 6)::jsonb AS geometry
        FROM simpul.zona_bahaya
        WHERE (%(j)s::text IS NULL OR jenis = %(j)s) AND (%(k)s::text IS NULL OR kode_gunung = %(k)s)
        ORDER BY id;
        """,
        {"j": jenis, "k": kode_gunung.upper() if kode_gunung else None},
    )
    return ok(
        _fc(rows),
        catatan="Radius rekomendasi diturunkan SIMPUL dari teks rekomendasi MAGMA (lingkaran dari puncak); "
        "sektor bahaya spesifik di teks rekomendasi tidak digambar.",
    )


@router.get("/desa")
async def cari_desa(q: str = Query(..., min_length=2), limit: int = Query(20, ge=1, le=100)):
    rows = await _rows(
        """
        SELECT kode_desa, nama, kecamatan, kabupaten, penduduk,
               ARRAY[ST_X(titik_pusat), ST_Y(titik_pusat)] AS titik_pusat
        FROM simpul.desa WHERE nama ILIKE %s OR kecamatan ILIKE %s
        ORDER BY penduduk DESC LIMIT %s;
        """,
        (f"%{q}%", f"%{q}%", limit),
    )
    return ok(rows, jumlah=len(rows))


@router.get("/desa/{kode_desa}")
async def desa(kode_desa: str):
    rows = await _rows(
        """
        SELECT kode_desa, nama, kecamatan, kabupaten, provinsi, kode_aoi, penduduk, tahun_penduduk,
               sumber_penduduk, ROUND((ST_Area(geom::geography) / 1e6)::numeric, 2) AS luas_km2,
               ARRAY[ST_X(titik_pusat), ST_Y(titik_pusat)] AS titik_pusat,
               ST_AsGeoJSON(geom, 6)::jsonb AS geometri
        FROM simpul.desa WHERE kode_desa = %s;
        """,
        (kode_desa,),
    )
    if not rows:
        raise tidak_ditemukan(f"desa '{kode_desa}' tidak ada")
    d = rows[0]
    d["akses_dasar"] = await _rows(
        """
        SELECT jenis, ROUND(waktu_rata2_s) AS waktu_rata2_s, ROUND(porsi_dalam_ambang::numeric, 3) AS porsi_dalam_ambang,
               ambang_s, ROUND(penduduk_tanpa_jalur) AS penduduk_tanpa_jalur
        FROM simpul.desa_akses WHERE kode_desa = %s ORDER BY jenis;
        """,
        (kode_desa,),
    )
    d["penduduk_tanpa_akses_jalan"] = round(
        state.graf.desa[kode_desa].penduduk_tanpa_akses_jalan if kode_desa in state.graf.desa else 0
    )
    d["fasilitas_di_desa"] = await _rows(
        """
        SELECT f.id, f.jenis, f.nama FROM simpul.fasilitas f, simpul.desa d
        WHERE d.kode_desa = %s AND ST_Intersects(d.geom, f.geom) ORDER BY f.bobot_kritis DESC, f.jenis LIMIT 50;
        """,
        (kode_desa,),
    )
    d["ruas_kritis"] = await _rows(
        """
        SELECT r.ruas_id, r.nama, r.highway, r.is_jembatan, rd.peringkat, ROUND(rd.skor::numeric, 3) AS skor,
               (e->>'populasi')::int AS penduduk_desa_terisolasi, (e->>'porsi')::float AS porsi
        FROM simpul.ruas_dampak rd
        JOIN simpul.ruas_jalan r USING (ruas_id),
             LATERAL jsonb_array_elements(rd.desa_terdampak) e
        WHERE rd.desa_terdampak IS NOT NULL AND e->>'kode_desa' = %s
        ORDER BY (e->>'populasi')::int DESC, rd.peringkat LIMIT 10;
        """,
        (kode_desa,),
    )
    return ok(d)


async def _ruas(ruas_id: int) -> dict[str, Any] | None:
    rows = await _rows(
        """
        SELECT r.ruas_id, r.nama, r.highway, r.is_jembatan, r.is_graph_bridge, ROUND(r.panjang_m::numeric, 1) AS panjang_m,
               r.kecepatan_kmh, ROUND(r.waktu_tempuh_s::numeric, 1) AS waktu_tempuh_s, r.osm_way_ids,
               ST_AsGeoJSON(r.geom, 6)::jsonb AS geometri,
               to_jsonb(d) - 'ruas_id' AS dampak
        FROM simpul.ruas_jalan r LEFT JOIN simpul.ruas_dampak d USING (ruas_id)
        WHERE r.ruas_id = %s;
        """,
        (ruas_id,),
    )
    return rows[0] if rows else None


@router.get("/ruas/terdekat")
async def ruas_terdekat(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    radius_m: float = Query(200, gt=0, le=2000),
):
    rows = await _rows(
        """
        SELECT ruas_id, ROUND(ST_Distance(geom::geography, p::geography)::numeric, 1) AS jarak_m
        FROM simpul.ruas_jalan, (SELECT ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326) AS p) q
        WHERE ST_DWithin(geom::geography, p::geography, %(r)s)
        ORDER BY geom <-> p LIMIT 1;
        """,
        {"lat": lat, "lon": lon, "r": radius_m},
    )
    if not rows:
        raise tidak_ditemukan(f"tidak ada ruas dalam {radius_m:g} m dari titik klik")
    r = await _ruas(rows[0]["ruas_id"])
    r["jarak_m"] = rows[0]["jarak_m"]
    return ok(r)


@router.get("/ruas/{ruas_id}")
async def ruas(ruas_id: int):
    r = await _ruas(ruas_id)
    if not r:
        raise tidak_ditemukan(f"ruas {ruas_id} tidak ada")
    return ok(r, versi_graf=state.graf.versi_graf)
