"""
Orkestrasi analisis SIMPUL: memuat graf dari PostGIS, job pra-hitung (Langkah 3, 5, 6),
zona bahaya dari status MAGMA, dan cache prioritas dalam memori.

Komputasi berat (networkx) berjalan di thread agar event loop FastAPI tetap responsif;
graf baru dibangun terpisah lalu ditukar secara atomik.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from psycopg.types.json import Jsonb

from app.db import get_pool
from app.graf import GrafJalan, JENIS_DEFAULT
from app.skor import KomponenRuas, b_zona, hitung_skor, m_zona, radius_rekomendasi_km
from app.settings import get_settings

logger = logging.getLogger("simpul.analisis")

# Jenis fasilitas untuk komponen D (tambahan orang-jam) [ASUMSI]
JENIS_DETOUR = ("puskesmas", "rumah_sakit")


class StatusAnalisis:
    """Pemegang graf aktif, data prioritas, dan status job (satu proses, --workers 1)."""

    def __init__(self) -> None:
        self.graf: GrafJalan = GrafJalan()
        self.prioritas: list[dict[str, Any]] = []  # baris ruas_dampak + atribut ruas
        self.jobs: dict[str, dict[str, Any]] = {}
        self._lock = asyncio.Lock()
        self.status_gunung_dipakai: dict[str, Any] = {}

    def job_aktif(self) -> dict[str, Any] | None:
        for j in self.jobs.values():
            if j["status"] in ("antre", "berjalan"):
                return j
        return None


state = StatusAnalisis()


# ------------------------------------------------------------------ Pemuatan
async def _fetch(sql: str, params: Any = None) -> list[dict[str, Any]]:
    async with get_pool().connection() as conn, conn.cursor() as cur:
        await cur.execute(sql, params)
        return await cur.fetchall()


async def versi_graf_db() -> str:
    rows = await _fetch("SELECT versi FROM simpul.meta_dataset WHERE nama = 'OpenStreetMap';")
    return f"osm-{rows[0]['versi']}" if rows and rows[0]["versi"] else "osm-tidak-diketahui"


async def muat_graf() -> GrafJalan:
    """Baca ruas, titik, fasilitas, desa dari PostGIS lalu bangun graf di thread terpisah."""
    ruas = await _fetch("SELECT ruas_id, u, v, waktu_tempuh_s FROM simpul.ruas_jalan;")
    titik = await _fetch(
        "SELECT id, kode_desa, populasi, node_id, jarak_snap_m, tanpa_akses_jalan FROM simpul.titik_populasi;"
    )
    fas = await _fetch("SELECT id, jenis, nama, bobot_kritis, node_id FROM simpul.fasilitas;")
    desa = await _fetch("SELECT kode_desa, nama, kecamatan, kabupaten, penduduk FROM simpul.desa;")
    versi = await versi_graf_db()

    def _bangun() -> GrafJalan:
        return GrafJalan(versi).bangun(
            ((r["ruas_id"], r["u"], r["v"], r["waktu_tempuh_s"]) for r in ruas), titik, fas, desa
        )

    graf = await asyncio.to_thread(_bangun)
    state.graf = graf
    await muat_prioritas()
    return graf


async def muat_prioritas() -> None:
    rows = await _fetch(
        """
        SELECT d.ruas_id, d.populasi_terisolasi, d.fasilitas_terputus, d.jumlah_fasilitas_terputus,
               d.tambahan_orang_jam, d.tambahan_waktu_s, d.paparan_bahaya, d.zona, d.skor, d.peringkat,
               d.populasi_tanpa_faskes, r.nama, r.highway, r.is_jembatan, r.is_graph_bridge, r.panjang_m,
               ST_X(ST_LineInterpolatePoint(r.geom, 0.5)) AS lon,
               ST_Y(ST_LineInterpolatePoint(r.geom, 0.5)) AS lat,
               (SELECT a.kode FROM simpul.aoi a WHERE ST_Intersects(a.geom, r.geom) LIMIT 1) AS kode_aoi,
               ds.nama AS desa, ds.kecamatan
        FROM simpul.ruas_dampak d
        JOIN simpul.ruas_jalan r USING (ruas_id)
        -- Desa lokasi ruas (titik tengah), dipakai sebagai label bila ruas tidak bernama di OSM
        LEFT JOIN LATERAL (
            SELECT x.nama, x.kecamatan FROM simpul.desa x
            WHERE ST_Intersects(x.geom, ST_LineInterpolatePoint(r.geom, 0.5)) LIMIT 1
        ) ds ON TRUE
        WHERE d.populasi_terisolasi > 0 OR d.tambahan_orang_jam > 0 OR d.paparan_bahaya > 0
              OR d.jumlah_fasilitas_terputus > 0 OR r.is_jembatan;
        """
    )
    state.prioritas = rows
    logger.info("Data prioritas dimuat: %d ruas kandidat.", len(rows))


def hitung_prioritas(
    bobot: dict[str, float] | None,
    jenis_faskes: list[str] | None,
    kode_aoi: str | None = None,
) -> list[dict[str, Any]]:
    """Skor seluruh ruas kandidat dengan bobot pilihan pengguna (normalisasi atas seluruh AOI).

    Hasil disimpan per (daftar kandidat, bobot, jenis) karena satu perhitungan ~3 s untuk ~30 ribu ruas;
    penggeser bobot di antarmuka sering mengulang kombinasi yang sama."""
    rows = state.prioritas
    kunci = (id(rows), tuple(sorted((bobot or {}).items())), tuple(sorted(jenis_faskes or [])))
    semua = _CACHE_PRIORITAS.get(kunci)
    if semua is None:
        semua = _hitung_semua(rows, bobot, jenis_faskes)
        if len(_CACHE_PRIORITAS) >= 32:
            _CACHE_PRIORITAS.pop(next(iter(_CACHE_PRIORITAS)))
        _CACHE_PRIORITAS[kunci] = semua
    return [h for h in semua if not kode_aoi or h["baris"]["kode_aoi"] == kode_aoi]


_CACHE_PRIORITAS: dict[tuple, list[dict[str, Any]]] = {}


def _hitung_semua(rows, bobot, jenis_faskes) -> list[dict[str, Any]]:
    komponen = [
        KomponenRuas(
            ruas_id=r["ruas_id"],
            P=r["populasi_terisolasi"] or 0.0,
            F_per_jenis=r["fasilitas_terputus"] or {},
            H=r["paparan_bahaya"] or 0.0,
            D=r["tambahan_orang_jam"] or 0.0,
            J=1.0 if r["is_jembatan"] else 0.0,
        )
        for r in rows
    ]
    idx = {r["ruas_id"]: r for r in rows}
    hasil = hitung_skor(komponen, bobot, jenis_faskes)
    return [{**h, "baris": idx[h["ruas_id"]]} for h in hasil]


# ------------------------------------------------------------- Zona bahaya
async def bangun_zona_radius() -> dict[str, Any]:
    """Zona radius rekomendasi MAGMA untuk gunung di AOI, dari status terkini (tanpa mengubah status)."""
    rows = await _fetch(
        """
        SELECT s.kode_gunung, s.nama, s.status_mentah, s.level_angka, s.rekomendasi,
               s.waktu_pembaruan_magma, s.diambil_pada
        FROM simpul.v_status_terkini s
        WHERE s.geom IS NOT NULL AND s.kode_gunung IN (SELECT kode_gunung FROM simpul.aoi);
        """
    )
    ringkas = {}
    async with get_pool().connection() as conn:
        async with conn.cursor() as cur:
            for s in rows:
                r_km = radius_rekomendasi_km(s["rekomendasi"], s["level_angka"])
                await cur.execute(
                    "DELETE FROM simpul.zona_bahaya WHERE jenis = 'radius_rekomendasi' AND kode_gunung = %s;",
                    (s["kode_gunung"],),
                )
                if r_km > 0:
                    await cur.execute(
                        """
                        INSERT INTO simpul.zona_bahaya
                            (jenis, kode_gunung, tingkat, label, sumber, berlaku_sejak, diambil_pada, geom)
                        SELECT 'radius_rekomendasi', s.kode_gunung, s.level_angka, %s,
                               'Turunan SIMPUL dari teks rekomendasi MAGMA Indonesia',
                               s.waktu_pembaruan_magma, s.diambil_pada,
                               ST_Multi(ST_Buffer(s.geom::geography, %s)::geometry)
                        FROM simpul.v_status_terkini s WHERE s.kode_gunung = %s;
                        """,
                        (f"Radius {r_km:g} km dari puncak {s['nama']}", r_km * 1000, s["kode_gunung"]),
                    )
                ringkas[s["kode_gunung"]] = {
                    "status": s["status_mentah"],
                    "waktu_pembaruan_magma": s["waktu_pembaruan_magma"],
                    "radius_km": r_km,
                }
        await conn.commit()
    state.status_gunung_dipakai = ringkas
    return ringkas


async def hitung_paparan_bahaya() -> None:
    """H per ruas = max b(z)·m(z) atas zona yang beririsan (dihitung di PostGIS)."""
    zona = await _fetch(
        """
        SELECT z.id, z.jenis, z.tingkat, z.label, s.level_angka
        FROM simpul.zona_bahaya z
        LEFT JOIN simpul.v_status_terkini s USING (kode_gunung);
        """
    )
    async with get_pool().connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("UPDATE simpul.ruas_dampak SET paparan_bahaya = 0, zona = '{}';")
            for z in zona:
                if z["level_angka"] is None and z["jenis"] != "gerakan_tanah":
                    logger.warning("Level gunung untuk zona %s tidak terbaca; m = 1 (konservatif).", z["id"])
                h = b_zona(z["jenis"], z["tingkat"]) * m_zona(z["jenis"], z["level_angka"])
                await cur.execute(
                    """
                    UPDATE simpul.ruas_dampak d
                    SET paparan_bahaya = GREATEST(d.paparan_bahaya, %s),
                        zona = array_append(d.zona, %s)
                    FROM simpul.ruas_jalan r, simpul.zona_bahaya z
                    WHERE r.ruas_id = d.ruas_id AND z.id = %s AND ST_Intersects(r.geom, z.geom);
                    """,
                    (h, z["label"], z["id"]),
                )
        await conn.commit()


async def simpan_skor_default() -> None:
    """Simpan skor & peringkat dengan bobot default (dipakai tile peta dan /api/ruas)."""
    await muat_prioritas()
    hasil = hitung_prioritas(None, None)
    async with get_pool().connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("UPDATE simpul.ruas_dampak SET skor = 0, peringkat = NULL;")
            await cur.executemany(
                "UPDATE simpul.ruas_dampak SET skor = %s, peringkat = %s WHERE ruas_id = %s;",
                [(h["skor"], h["peringkat"], h["ruas_id"]) for h in hasil],
            )
        await conn.commit()
    await muat_prioritas()


async def perbarui_bahaya_dan_skor() -> None:
    """Dipanggil setelah status MAGMA berubah: zona → H → skor (tanpa menghitung ulang graf)."""
    await bangun_zona_radius()
    await hitung_paparan_bahaya()
    await simpan_skor_default()


# -------------------------------------------------------------- Job penuh
async def mulai_job_hitung_ulang() -> dict[str, Any]:
    aktif = state.job_aktif()
    if aktif:
        return aktif
    job = {
        "id": uuid.uuid4().hex[:12],
        "status": "antre",
        "tahap": None,
        "mulai": datetime.now(timezone.utc).isoformat(),
        "selesai": None,
        "galat": None,
        "ringkasan": None,
    }
    state.jobs[job["id"]] = job
    asyncio.create_task(_jalankan_job(job))
    return job


async def _jalankan_job(job: dict[str, Any]) -> None:
    settings = get_settings()
    t0 = time.perf_counter()
    job["status"] = "berjalan"
    try:
        job["tahap"] = "memuat graf"
        graf = await muat_graf()

        job["tahap"] = "pra-hitung graph bridge (Langkah 5)"
        dampak_bridge, komp2 = await asyncio.to_thread(graf.pra_hitung_bridge)

        job["tahap"] = "akses dasar desa (Langkah 3)"
        akses = await asyncio.to_thread(graf.akses_dasar_desa)

        job["tahap"] = f"tambahan waktu {settings.analisis_kandidat_detour} ruas kandidat"
        kandidat = await asyncio.to_thread(
            graf.kandidat_detour, settings.analisis_kandidat_detour, settings.analisis_sampel_betweenness
        )
        detour: dict[int, tuple[float, float | None]] = {}
        for i, rid in enumerate(kandidat, 1):
            job["tahap"] = f"tambahan waktu ruas kandidat {i}/{len(kandidat)}"
            sim = await asyncio.to_thread(graf.simulasi, rid, JENIS_DETOUR)
            orang_jam = sim["ringkasan"]["tambahan_orang_jam"]
            rata = [a.get("tambahan_waktu_rata2_s") for a in sim["akses_per_jenis"].values()]
            rata = [x for x in rata if x]
            detour[rid] = (orang_jam, max(rata) if rata else None)

        job["tahap"] = "desa terdampak ruas bridge teratas"
        teratas = sorted(dampak_bridge, key=lambda r: -dampak_bridge[r]["populasi_terisolasi"])[
            : settings.analisis_desa_terdampak_maks
        ]
        desa_terdampak = await asyncio.to_thread(lambda: {r: graf.desa_terdampak_bridge(r) for r in teratas})

        job["tahap"] = "menulis ruas_dampak"
        sekarang = datetime.now(timezone.utc)
        async with get_pool().connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("TRUNCATE simpul.ruas_dampak;")
                await cur.execute("UPDATE simpul.ruas_jalan SET is_graph_bridge = FALSE WHERE is_graph_bridge;")
                bridge_ids = list(dampak_bridge.keys())
                if bridge_ids:
                    await cur.execute(
                        "UPDATE simpul.ruas_jalan SET is_graph_bridge = TRUE WHERE ruas_id = ANY(%s);", (bridge_ids,)
                    )
                async with cur.copy(
                    """COPY simpul.ruas_dampak (ruas_id, populasi_terisolasi, populasi_tanpa_faskes,
                       fasilitas_terputus, jumlah_fasilitas_terputus, desa_terdampak, tambahan_waktu_s,
                       tambahan_orang_jam, versi_graf, dihitung_pada) FROM STDIN"""
                ) as copy:
                    for rid in graf.ruas_uv:
                        b = dampak_bridge.get(rid)
                        dj, rata = detour.get(rid, (0.0, None))
                        await copy.write_row(
                            (
                                rid,
                                b["populasi_terisolasi"] if b else 0.0,
                                Jsonb(b["populasi_tanpa_faskes"] if b else {}),
                                Jsonb(b["fasilitas_terputus"] if b else {}),
                                b["jumlah_fasilitas_terputus"] if b else 0,
                                Jsonb(desa_terdampak[rid]) if rid in desa_terdampak else None,
                                rata,
                                dj,
                                graf.versi_graf,
                                sekarang,
                            )
                        )
                await cur.execute("TRUNCATE simpul.desa_akses;")
                async with cur.copy(
                    """COPY simpul.desa_akses (kode_desa, jenis, waktu_rata2_s, porsi_dalam_ambang, ambang_s,
                       penduduk_tanpa_jalur) FROM STDIN"""
                ) as copy:
                    for a in akses:
                        await copy.write_row(
                            (a["kode_desa"], a["jenis"], a["waktu_rata2_s"], a["porsi_dalam_ambang"],
                             a["ambang_s"], a["penduduk_tanpa_jalur"])
                        )
                await cur.execute("CREATE TEMP TABLE tmp_komp (node_id BIGINT, komponen INTEGER) ON COMMIT DROP;")
                async with cur.copy("COPY tmp_komp (node_id, komponen) FROM STDIN") as copy:
                    for n, c in komp2.items():
                        await copy.write_row((n, c))
                await cur.execute(
                    "UPDATE simpul.node_jalan n SET komponen = t.komponen FROM tmp_komp t WHERE t.node_id = n.node_id;"
                )
            await conn.commit()

        job["tahap"] = "zona bahaya & skor (Langkah 6)"
        await perbarui_bahaya_dan_skor()

        job["ringkasan"] = {
            "graf": graf.stats(),
            "ruas_bridge_berdampak": sum(1 for b in dampak_bridge.values() if b["populasi_terisolasi"] > 0),
            "ruas_kandidat_detour": len(kandidat),
            "zona": state.status_gunung_dipakai,
            "durasi_s": round(time.perf_counter() - t0, 1),
        }
        job["status"] = "selesai"
        logger.info("Job hitung ulang selesai: %s", job["ringkasan"])
    except Exception as exc:  # noqa: BLE001
        logger.exception("Job hitung ulang gagal")
        job["status"] = "gagal"
        job["galat"] = str(exc)
    finally:
        job["tahap"] = None
        job["selesai"] = datetime.now(timezone.utc).isoformat()


async def simulasi(ruas_id: int, jenis: list[str] | None) -> dict[str, Any]:
    return await asyncio.to_thread(state.graf.simulasi, ruas_id, jenis or JENIS_DEFAULT)
