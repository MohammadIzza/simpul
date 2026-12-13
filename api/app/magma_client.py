"""
Klien MAGMA Indonesia Open API v2 (PVMBG / Badan Geologi Kementerian ESDM).

Satu-satunya modul yang menyentuh MAGMA. Rujukan: dokumentasi Postman
"MAGMA - OPEN API v2" (https://documenter.getpostman.com/view/8106830/2sBY4Mu1rW).

Aturan panitia yang ditegakkan di sini:
- Login & seluruh permintaan hanya dari backend; App ID/Secret Key dibaca dari env.
- Login maksimal 1x per jam; token disimpan di `simpul.token_magma` dan dipakai ulang
  sampai `expired_at` dari respons login.
- Tidak ada dua panggilan keluar ke MAGMA berjarak < 3 detik (kunci global + jeda).
- Hanya endpoint di allowlist `MAGMA_ENDPOINTS` yang boleh dipanggil.
- Status gunung api disimpan & ditampilkan persis seperti dari MAGMA.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from psycopg.types.json import Jsonb

from app.db import cache_ambil, cache_simpan, get_pool
from app.settings import Settings

logger = logging.getLogger("simpul.magma")

# Allowlist: hanya path yang tertulis di dokumentasi resmi MAGMA Open API v2.
MAGMA_ENDPOINTS: dict[str, tuple[str, str]] = {
    # Authentication > Login (kredensial dikirim sebagai query parameter)
    "login": ("POST", "/api/login/stakeholder"),
    # Gunung Api > Daftar Gunung Api Aktif (array: ga_code, ga_nama_gapi, ga_status, since, ...)
    "gunung_api_list": ("GET", "/api/v2/volcano/list"),
    # Gunung Api > Tingkat Aktivitas Gunung Api (latest[].level/status/daftar_gunungapi)
    "gunung_api_status": ("GET", "/api/v2/volcano/list/status"),
    # Gunung Api > VAR daftar laporan (laporan_terakhir.rekomendasi, koordinat)
    "gunung_api_var": ("GET", "/api/v2/volcano/var"),
}


MIN_INTERVAL_FLOOR_S = 3.0
LOGIN_COOLDOWN = timedelta(hours=1)
RETRY_DELAYS_S = (3.0, 9.0)

# Label resmi tingkat aktivitas sesuai dokumentasi MAGMA (dipakai hanya bila
# endpoint status tidak memberikan string label).
LEVEL_LABELS = {
    1: "Level I (Normal)",
    2: "Level II (Waspada)",
    3: "Level III (Siaga)",
    4: "Level IV (Awas)",
}

DEFAULT_RADIUS_BY_LEVEL = {1: 2.0, 2: 4.0, 3: 7.0, 4: 10.0}

TZ_BY_TYPE = {7: "Asia/Jakarta", 8: "Asia/Makassar", 9: "Asia/Jayapura"}


class MagmaError(RuntimeError):
    """Galat saat memanggil MAGMA."""


class MagmaRateLimited(MagmaError):
    def __init__(self, retry_after_s: float | None, message: str = "") -> None:
        super().__init__(message or f"MAGMA 429, Retry-After={retry_after_s}")
        self.retry_after_s = retry_after_s


# --- Penjaga laju global (satu proses; uvicorn wajib --workers 1) ------------------
_lock = asyncio.Lock()
_last_call_monotonic: float = 0.0


def min_interval_s(settings: Settings) -> float:
    return max(MIN_INTERVAL_FLOOR_S, float(settings.magma_min_interval_seconds))


async def _wait_rate_gate(interval_s: float) -> None:
    """Dipanggil di dalam `_lock`: pastikan jarak antar panggilan keluar >= interval_s."""
    global _last_call_monotonic
    tunggu = interval_s - (time.monotonic() - _last_call_monotonic)
    if tunggu > 0:
        await asyncio.sleep(tunggu)
    _last_call_monotonic = time.monotonic()


def parse_level_aktivitas(raw_status: Any) -> tuple[int, str]:
    """Parse level 1–4 dari angka/teks MAGMA. Hanya untuk skor & radius internal."""
    if isinstance(raw_status, int) and 1 <= raw_status <= 4:
        return raw_status, LEVEL_LABELS[raw_status]
    text = str(raw_status or "").strip().lower()
    if text.isdigit() and 1 <= int(text) <= 4:
        return int(text), LEVEL_LABELS[int(text)]
    if "awas" in text or re.search(r"\biv\b", text):
        return 4, LEVEL_LABELS[4]
    if "siaga" in text or re.search(r"\biii\b", text):
        return 3, LEVEL_LABELS[3]
    if "waspada" in text or re.search(r"\bii\b", text):
        return 2, LEVEL_LABELS[2]
    return 1, LEVEL_LABELS[1]


def extract_radius_km(rekomendasi: str | None, level: int) -> float:
    if rekomendasi:
        matches = re.findall(r"(\d+(?:[.,]\d+)?)\s*km", rekomendasi.lower())
        values = [float(m.replace(",", ".")) for m in matches]
        bounded = [v for v in values if 0.5 <= v <= 30.0]
        if bounded:
            return max(bounded)
    return DEFAULT_RADIUS_BY_LEVEL.get(level, 3.0)


def parse_since(since: Any) -> datetime | None:
    """`since` = {date: 'Y-m-d', timezone_type: 7|8|9, timezone: 'Asia/...'} → awal hari lokal."""
    if not isinstance(since, dict) or not since.get("date"):
        return None
    try:
        d = date.fromisoformat(str(since["date"])[:10])
    except ValueError:
        return None
    tzname = since.get("timezone") or TZ_BY_TYPE.get(since.get("timezone_type"), "Asia/Jakarta")
    try:
        tz = ZoneInfo(str(tzname))
    except Exception:
        tz = ZoneInfo("Asia/Jakarta")
    return datetime.combine(d, dtime(0, 0), tzinfo=tz)


def parse_expired_at(raw: Any) -> datetime:
    """Token berlaku sampai 00:00 UTC hari setelah `expired_at` (dokumentasi Login)."""
    try:
        d = datetime.strptime(str(raw)[:10], "%Y-%m-%d").date()
        return datetime.combine(d + timedelta(days=1), dtime(0, 0), tzinfo=timezone.utc)
    except Exception:
        return datetime.now(timezone.utc) + timedelta(hours=23)


def build_status_labels(status_body: Any) -> dict[str, str]:
    """Dari /volcano/list/status: peta nama gunung → string status persis MAGMA."""
    labels: dict[str, str] = {}
    latest = status_body.get("latest") if isinstance(status_body, dict) else None
    for entry in latest or []:
        label = entry.get("status")
        for item in entry.get("daftar_gunungapi") or []:
            name = item.get("name") if isinstance(item, dict) else item
            if name and label:
                labels[str(name)] = str(label)
    return labels


def parse_noticenumber(nomor: Any, tz: ZoneInfo) -> datetime | None:
    """noticenumber VAR 'YYYYMMDDHHMM' (mis. 202612042400 = laporan 24 jam berakhir 24:00) → waktu lokal."""
    teks = str(nomor or "")
    if not re.fullmatch(r"\d{12}", teks):
        return None
    try:
        d = date(int(teks[:4]), int(teks[4:6]), int(teks[6:8]))
        jam, menit = int(teks[8:10]), int(teks[10:12])
    except ValueError:
        return None
    return datetime.combine(d, dtime(0, 0), tzinfo=tz) + timedelta(hours=jam, minutes=menit)


def build_var_index(var_body: Any) -> dict[str, dict[str, Any]]:
    """Dari /volcano/var: peta ga_code → {rekomendasi, tanggal, noticenumber, deskripsi}."""
    index: dict[str, dict[str, Any]] = {}
    for item in var_body if isinstance(var_body, list) else []:
        ga = item.get("gunung_api") or {}
        lap = item.get("laporan_terakhir") or {}
        code = str(ga.get("code") or "").strip().upper()
        if code:
            index[code] = {
                "rekomendasi": lap.get("rekomendasi"),
                "tanggal": lap.get("tanggal"),
                "noticenumber": lap.get("noticenumber"),
                "visual": (lap.get("visual") or {}).get("deskripsi"),
            }
    return index


def normalize_record(
    raw: dict[str, Any],
    status_labels: dict[str, str],
    var_index: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """Ubah satu item /volcano/list ke baris `simpul.gunung_api_status`. Nama & status tidak diubah."""
    kode = str(raw.get("ga_code") or "").strip().upper()
    nama = str(raw.get("ga_nama_gapi") or "").strip()
    lon, lat = raw.get("ga_lon_gapi"), raw.get("ga_lat_gapi")
    if not kode or not nama:
        return None

    level, label_default = parse_level_aktivitas(raw.get("ga_status"))
    status_mentah = status_labels.get(nama) or label_default
    var = var_index.get(kode, {})
    rekomendasi = var.get("rekomendasi")
    rekomendasi = str(rekomendasi) if rekomendasi else None
    berlaku_sejak = parse_since(raw.get("since"))
    tz = berlaku_sejak.tzinfo if berlaku_sejak else ZoneInfo("Asia/Jakarta")
    waktu = parse_noticenumber(var.get("noticenumber"), tz)  # type: ignore[arg-type]
    if waktu is None and var.get("tanggal"):
        try:
            waktu = datetime.combine(date.fromisoformat(str(var["tanggal"])[:10]), dtime(0, 0), tzinfo=tz)
        except ValueError:
            waktu = None
    waktu = waktu or berlaku_sejak
    if waktu is None:
        return None
    elev = raw.get("ga_elev_gapi")

    return {
        "kode_gunung": kode,
        "nama": nama,
        "status_mentah": status_mentah,
        "level_angka": level if raw.get("ga_status") is not None else None,
        "rekomendasi": rekomendasi,
        "kabupaten": raw.get("ga_kab_gapi"),
        "provinsi": raw.get("ga_prov_gapi"),
        "elevasi_m": float(elev) if elev not in (None, "") else None,
        "waktu_pembaruan_magma": waktu,
        "berlaku_sejak": berlaku_sejak,
        "lon": float(lon) if lon is not None else None,
        "lat": float(lat) if lat is not None else None,
        "payload": {"list": raw, "var": var or None},
    }


class MagmaClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.base_url = settings.magma_base_url.rstrip("/")
        self.interval_s = min_interval_s(settings)
        self._transport = transport

    # ------------------------------------------------------------------ HTTP
    async def _call(
        self,
        nama: str,
        *,
        params: dict[str, Any] | None = None,
        token: str | None = None,
    ) -> httpx.Response:
        """Satu-satunya jalur keluar ke MAGMA: allowlist + jeda >= 3 s + retry terbatas."""
        if nama not in MAGMA_ENDPOINTS:
            raise ValueError(f"endpoint {nama!r} tidak ada di allowlist MAGMA")
        method, path = MAGMA_ENDPOINTS[nama]
        headers = {"Accept": "application/json", "User-Agent": "SIMPUL-WebGIS/1.0"}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        percobaan = 0
        while True:
            async with _lock:
                await _wait_rate_gate(self.interval_s)
                try:
                    async with httpx.AsyncClient(
                        base_url=self.base_url,
                        timeout=self.settings.magma_timeout_seconds,
                        transport=self._transport,
                    ) as client:
                        resp = await client.request(method, path, params=params, headers=headers)
                except httpx.TransportError as exc:
                    resp, galat = None, exc
                else:
                    galat = None

            if resp is not None and resp.status_code == 429:
                retry_after = resp.headers.get("Retry-After")
                raise MagmaRateLimited(float(retry_after) if retry_after and retry_after.isdigit() else None,
                                       _message(resp))
            boleh_retry = galat is not None or (resp is not None and resp.status_code >= 500)
            if boleh_retry and nama != "login" and percobaan < len(RETRY_DELAYS_S):
                await asyncio.sleep(RETRY_DELAYS_S[percobaan])
                percobaan += 1
                continue
            if galat is not None:
                raise MagmaError(f"jaringan ke MAGMA gagal: {galat}") from galat
            return resp  # type: ignore[return-value]

    # ----------------------------------------------------------------- Token
    async def _token_row(self) -> dict[str, Any] | None:
        async with get_pool().connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "SELECT token, login_pada, percobaan_login_pada, kedaluwarsa_pada FROM simpul.token_magma WHERE id = 1;"
            )
            return await cur.fetchone()

    async def _exec(self, sql: str, params: tuple) -> None:
        async with get_pool().connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
            await conn.commit()

    async def _invalidate_token(self) -> None:
        await self._exec("UPDATE simpul.token_magma SET kedaluwarsa_pada = NOW() WHERE id = %s;", (1,))

    async def ensure_token(self, force_login: bool = False) -> str | None:
        """Pakai token tersimpan; login hanya bila perlu DAN percobaan login terakhir >= 1 jam lalu."""
        row = await self._token_row()
        now = datetime.now(timezone.utc)
        if (
            row and row["token"] and not force_login
            and row["kedaluwarsa_pada"] and row["kedaluwarsa_pada"] > now + timedelta(minutes=2)
        ):
            return str(row["token"])

        if not (self.settings.magma_app_id and self.settings.magma_secret_key):
            logger.warning("MAGMA_APP_ID / MAGMA_SECRET_KEY kosong; sinkronisasi MAGMA dilewati.")
            return None

        last = row["percobaan_login_pada"] if row else None
        if last and now - last < LOGIN_COOLDOWN:
            logger.warning("Login MAGMA ditunda: percobaan terakhir %s (< 1 jam).", last.isoformat())
            return None

        await self._exec(
            """
            INSERT INTO simpul.token_magma (id, percobaan_login_pada) VALUES (1, %s)
            ON CONFLICT (id) DO UPDATE SET percobaan_login_pada = EXCLUDED.percobaan_login_pada;
            """,
            (now,),
        )
        try:
            resp = await self._call(
                "login",
                params={"app_id": self.settings.magma_app_id, "secret_key": self.settings.magma_secret_key},
            )
        except MagmaRateLimited as exc:
            logger.warning("Login MAGMA dibatasi (429): %s", exc)
            return None
        if resp.status_code != 200:
            logger.error("Login MAGMA gagal HTTP %s: %s", resp.status_code, _message(resp))
            return None
        body = resp.json()
        token = body.get("token")
        if not token:
            logger.error("Respons login MAGMA tidak memuat field 'token'.")
            return None
        expires_at = parse_expired_at(body.get("expired_at"))
        await self._exec(
            "UPDATE simpul.token_magma SET token = %s, login_pada = %s, kedaluwarsa_pada = %s WHERE id = 1;",
            (str(token), now, expires_at),
        )
        logger.info("Login MAGMA sukses; token berlaku sampai %s (sisa %s hari).",
                    expires_at.isoformat(), body.get("days_remaining"))
        return str(token)

    async def _get_json(self, nama: str, token: str) -> Any:
        resp = await self._call(nama, token=token)
        if resp.status_code == 401:
            await self._invalidate_token()
            raise MagmaError(f"{nama}: token ditolak (401)")
        if resp.status_code != 200:
            raise MagmaError(f"{nama}: HTTP {resp.status_code} {_message(resp)}")
        return resp.json()

    # ------------------------------------------------------------------ Sync
    async def _ambil(self, nama: str, token: str | None) -> tuple[Any, bool]:
        """Ambil satu endpoint: pakai cache segar; bila tarikan gagal, pakai cache basi (<= 24 jam)."""
        cache = await cache_ambil(nama)
        if cache and cache["segar"]:
            return cache["body"], True
        try:
            if not token:
                raise MagmaError("tidak ada token MAGMA")
            body = await self._get_json(nama, token)
        except MagmaError as exc:
            if cache:
                logger.warning("%s gagal (%s); memakai cache basi dari %s.", nama, exc, cache["diambil_pada"])
                return cache["body"], False
            raise
        await cache_simpan(
            nama, None, body,
            segar_s=self.settings.magma_cache_ttl_seconds, basi_s=self.settings.magma_basi_maks_seconds,
        )
        return body, True

    async def sync_to_postgis(self) -> dict[str, Any]:
        """Tarik MAGMA, simpan baris status baru hanya bila waktu pembaruan MAGMA berubah."""
        now_iso = datetime.now(timezone.utc).isoformat()
        token: str | None = None
        segar_semua = True
        try:
            cache_list = await cache_ambil("gunung_api_list")
            if not (cache_list and cache_list["segar"]):
                token = await self.ensure_token()
            data = {}
            for nama in ("gunung_api_list", "gunung_api_status", "gunung_api_var"):
                data[nama], segar = await self._ambil(nama, token)
                segar_semua = segar_semua and segar
        except MagmaError as exc:
            logger.warning("Sinkronisasi MAGMA gagal: %s (data lama tetap dilayani).", exc)
            return {"status": "gagal", "detail": str(exc), "baru": 0, "synced_at": now_iso}

        labels = build_status_labels(data["gunung_api_status"])
        var_index = build_var_index(data["gunung_api_var"])
        records = [r for raw in (data["gunung_api_list"] or []) if (r := normalize_record(raw, labels, var_index))]

        baru: list[str] = []
        async with get_pool().connection() as conn:
            async with conn.cursor() as cur:
                for rec in records:
                    await cur.execute(
                        """
                        INSERT INTO simpul.gunung_api_status (
                            kode_gunung, nama, status_mentah, level_angka, rekomendasi, kabupaten, provinsi,
                            elevasi_m, waktu_pembaruan_magma, berlaku_sejak, diambil_pada, payload, geom
                        ) VALUES (
                            %(kode_gunung)s, %(nama)s, %(status_mentah)s, %(level_angka)s, %(rekomendasi)s,
                            %(kabupaten)s, %(provinsi)s, %(elevasi_m)s, %(waktu_pembaruan_magma)s,
                            %(berlaku_sejak)s, NOW(), %(payload)s,
                            CASE WHEN %(lon)s::float8 IS NULL THEN NULL
                                 ELSE ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326) END
                        )
                        ON CONFLICT (kode_gunung, waktu_pembaruan_magma) DO UPDATE SET
                            diambil_pada = NOW()
                        RETURNING (xmax = 0) AS baru;
                        """,
                        {**rec, "payload": Jsonb(rec["payload"])},
                    )
                    row = await cur.fetchone()
                    if row and row["baru"]:
                        baru.append(rec["kode_gunung"])
            await conn.commit()

        logger.info("Sinkronisasi MAGMA: %d gunung, %d pembaruan baru.", len(records), len(baru))
        return {"status": "synced" if segar_semua else "basi", "gunung": len(records), "baru": len(baru),
                "kode_baru": baru[:20], "synced_at": now_iso}


def _message(resp: httpx.Response) -> str:
    try:
        return str(resp.json().get("message", ""))[:200]
    except Exception:
        return resp.text[:200]
