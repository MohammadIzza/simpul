"""Simulasi putus ruas, daftar prioritas (JSON & CSV), dan administrasi job analisis."""

from __future__ import annotations

import asyncio

import csv
import io
import secrets
from typing import Any

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app import analisis
from app.analisis import state
from app.db import cache_hapus, get_pool
from app.graf import JENIS_DEFAULT, JENIS_FASILITAS
from app.magma_client import MagmaClient
from app.respon import PENAFIAN_SKOR, GalatSimpul, belum_siap, ok, tidak_ditemukan, tidak_valid
from app.settings import get_settings
from app.skor import normalisasi_bobot

router = APIRouter(prefix="/api", tags=["Analisis"])

BATAS_RUAS_GEOMETRI = 4000


def _graf_siap() -> None:
    if state.graf.G.number_of_nodes() == 0:
        raise belum_siap("graf jalan belum termuat; jalankan ETL lalu POST /api/admin/hitung-ulang")


def _cek_jenis(jenis: list[str] | None) -> list[str]:
    jenis = jenis or list(JENIS_DEFAULT)
    salah = [j for j in jenis if j not in JENIS_FASILITAS]
    if salah:
        raise tidak_valid(f"jenis_faskes tidak dikenal: {', '.join(salah)}")
    return jenis


# ------------------------------------------------------------------ Simulasi
class PermintaanSimulasi(BaseModel):
    ruas_id: int
    jenis_faskes: list[str] = Field(default_factory=lambda: list(JENIS_DEFAULT))
    sertakan_geometri: bool = True


async def _rows(sql: str, params: Any) -> list[dict[str, Any]]:
    async with get_pool().connection() as conn, conn.cursor() as cur:
        await cur.execute(sql, params)
        return await cur.fetchall()


@router.post("/simulasi")
async def simulasi(req: PermintaanSimulasi):
    _graf_siap()
    jenis = _cek_jenis(req.jenis_faskes)
    info = await _rows(
        """SELECT r.ruas_id, r.nama, r.highway, r.is_jembatan, ROUND(r.panjang_m::numeric, 1) AS panjang_m,
                  ds.nama AS desa, ds.kecamatan, ST_AsGeoJSON(r.geom, 6)::jsonb AS geometry
           FROM simpul.ruas_jalan r
           LEFT JOIN LATERAL (
               SELECT x.nama, x.kecamatan FROM simpul.desa x
               WHERE ST_Intersects(x.geom, ST_LineInterpolatePoint(r.geom, 0.5)) LIMIT 1
           ) ds ON TRUE
           WHERE r.ruas_id = %s;""",
        (req.ruas_id,),
    )
    if not info:
        raise tidak_ditemukan(f"ruas {req.ruas_id} tidak ada")
    try:
        hasil = await analisis.simulasi(req.ruas_id, jenis)
    except KeyError:
        raise tidak_ditemukan(f"ruas {req.ruas_id} tidak ada di graf termuat") from None

    ruas = dict(info[0])
    geom_putus = ruas.pop("geometry")
    ruas["is_graph_bridge"] = hasil["is_graph_bridge"]
    data: dict[str, Any] = {
        "ruas": ruas,
        "ringkasan": hasil["ringkasan"],
        "desa": hasil["desa"],
        "fasilitas_terputus": hasil["fasilitas_terputus"],
        "fasilitas_kehilangan_pengguna": hasil["fasilitas_kehilangan_pengguna"],
        "akses_per_jenis": hasil["akses_per_jenis"],
    }
    if req.sertakan_geometri:
        nodes = hasil.get("node_sisi_terputus") or []
        sisi = []
        if nodes:
            sisi = await _rows(
                """SELECT ruas_id, highway, ST_AsGeoJSON(geom, 5)::jsonb AS geometry
                   FROM simpul.ruas_jalan WHERE u = ANY(%s) AND v = ANY(%s) LIMIT %s;""",
                (nodes, nodes, BATAS_RUAS_GEOMETRI),
            )
        kode = [d["kode_desa"] for d in hasil["desa"][:100]]
        desa_geo = []
        if kode:
            desa_geo = await _rows(
                "SELECT kode_desa, nama, ST_AsGeoJSON(geom, 5)::jsonb AS geometry FROM simpul.desa WHERE kode_desa = ANY(%s);",
                (kode,),
            )
            atribut = {d["kode_desa"]: d for d in hasil["desa"]}
            for g in desa_geo:
                a = atribut.get(g["kode_desa"], {})
                g["status"] = a.get("status")
                g["porsi"] = a.get("porsi")
        data["geometri"] = {
            "ruas_putus": {"type": "Feature", "geometry": geom_putus, "properties": {"ruas_id": req.ruas_id}},
            "ruas_sisi_terputus": {
                "type": "FeatureCollection",
                "features": [{"type": "Feature", "geometry": r.pop("geometry"), "properties": r} for r in sisi],
            },
            "desa_terdampak": {
                "type": "FeatureCollection",
                "features": [{"type": "Feature", "geometry": r.pop("geometry"), "properties": r} for r in desa_geo],
            },
        }
    return ok(
        data,
        versi_graf=state.graf.versi_graf,
        metode=hasil["metode"],
        durasi_ms=hasil["durasi_ms"],
        jenis_faskes=jenis,
    )


# ----------------------------------------------------------------- Prioritas
def _parameter_prioritas(
    limit: int = Query(20, ge=1, le=200),
    jenis_faskes: list[str] | None = Query(None),
    w_pop: float | None = Query(None, ge=0),
    w_faskes: float | None = Query(None, ge=0),
    w_bahaya: float | None = Query(None, ge=0),
    w_detour: float | None = Query(None, ge=0),
    w_jembatan: float | None = Query(None, ge=0),
    aoi: str | None = Query(None, description="Kode area kajian, mis. MER atau SMR"),
) -> dict[str, Any]:
    bobot = {"pop": w_pop, "faskes": w_faskes, "bahaya": w_bahaya, "detour": w_detour, "jembatan": w_jembatan}
    try:
        bobot_n = normalisasi_bobot(bobot)
    except ValueError as exc:
        raise tidak_valid(str(exc)) from None
    return {"limit": limit, "jenis": _cek_jenis(jenis_faskes) if jenis_faskes else None, "bobot": bobot_n,
            "aoi": aoi.upper() if aoi else None}


def _daftar(p: dict[str, Any]) -> list[dict[str, Any]]:
    if not state.prioritas:
        raise belum_siap("ruas_dampak belum dihitung; POST /api/admin/hitung-ulang")
    hasil = analisis.hitung_prioritas(p["bobot"], p["jenis"], p["aoi"])[: p["limit"]]
    out = []
    for i, h in enumerate(hasil, 1):
        r = h["baris"]
        out.append(
            {
                "peringkat": i,
                "peringkat_global": h["peringkat"],
                "ruas_id": h["ruas_id"],
                "nama": r["nama"],
                "desa": r.get("desa"),
                "kecamatan": r.get("kecamatan"),
                "highway": r["highway"],
                "is_jembatan": r["is_jembatan"],
                "is_graph_bridge": r["is_graph_bridge"],
                "skor": round(h["skor"], 4),
                "komponen": {k: round(v, 3) for k, v in h["komponen"].items()},
                "penduduk_terisolasi": round(r["populasi_terisolasi"] or 0),
                "fasilitas_terputus": r["jumlah_fasilitas_terputus"],
                "tambahan_orang_jam": round(r["tambahan_orang_jam"] or 0, 1),
                "zona": r["zona"],
                "kode_aoi": r["kode_aoi"],
                "centroid": [round(r["lon"], 6), round(r["lat"], 6)],
            }
        )
    return out


@router.get("/prioritas")
async def prioritas(p: dict[str, Any] = Depends(_parameter_prioritas)):
    return ok(
        await asyncio.to_thread(_daftar, p),  # perhitungan CPU di thread agar request lain tidak tertahan
        bobot=p["bobot"],
        jenis_faskes=p["jenis"] or "semua",
        versi_graf=state.graf.versi_graf,
        status_gunung_dipakai=state.status_gunung_dipakai,
        jumlah_kandidat=len(state.prioritas),
        penafian=PENAFIAN_SKOR,
    )


@router.get("/prioritas.csv")
async def prioritas_csv(p: dict[str, Any] = Depends(_parameter_prioritas)):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["peringkat", "ruas_id", "nama", "highway", "jembatan", "graph_bridge", "skor",
                "k_pop", "k_faskes", "k_bahaya", "k_detour", "k_jembatan", "penduduk_terisolasi",
                "fasilitas_terputus", "tambahan_orang_jam", "zona", "aoi", "lon", "lat"])
    for r in await asyncio.to_thread(_daftar, p):
        k = r["komponen"]
        w.writerow([r["peringkat"], r["ruas_id"], r["nama"] or "", r["highway"], int(r["is_jembatan"]),
                    int(r["is_graph_bridge"]), r["skor"], k["pop"], k["faskes"], k["bahaya"], k["detour"],
                    k["jembatan"], r["penduduk_terisolasi"], r["fasilitas_terputus"], r["tambahan_orang_jam"],
                    "; ".join(r["zona"] or []), r["kode_aoi"] or "", *r["centroid"]])
    w.writerow([])
    w.writerow([f"# {PENAFIAN_SKOR} Versi graf: {state.graf.versi_graf}. Bobot: {p['bobot']}"])
    return Response(
        content=buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="simpul_prioritas_ruas.csv"'},
    )


# ------------------------------------------------------------------- Admin
def verifikasi_admin(x_admin_token: str | None = Header(None, alias="X-Admin-Token")) -> None:
    if not x_admin_token or not secrets.compare_digest(x_admin_token, get_settings().admin_token):
        raise GalatSimpul(401, "tidak_berwenang", "header X-Admin-Token tidak valid")


admin = APIRouter(prefix="/api/admin", tags=["Admin"], dependencies=[Depends(verifikasi_admin)])


@admin.post("/hitung-ulang", status_code=202)
async def hitung_ulang():
    job = await analisis.mulai_job_hitung_ulang()
    return ok({"job_id": job["id"], "status": job["status"]})


@admin.get("/job/{job_id}")
async def status_job(job_id: str):
    job = state.jobs.get(job_id)
    if not job:
        raise tidak_ditemukan("job tidak dikenal")
    return ok(job)


@admin.post("/sync-magma")
async def sync_magma():
    hasil = await MagmaClient(get_settings()).sync_to_postgis()
    if state.prioritas:
        await analisis.perbarui_bahaya_dan_skor()
    return ok(hasil)


@admin.post("/reload-graf")
async def reload_graf():
    graf = await analisis.muat_graf()
    return ok(graf.stats())


@admin.delete("/cache")
async def hapus_cache(endpoint: str | None = None):
    return ok({"dihapus": await cache_hapus(endpoint)})
