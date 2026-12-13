"""
Klien Integrasi MAGMA Indonesia (PVMBG / Badan Geologi Kementerian ESDM).

Fitur utama:
- Penyimpanan token autentikasi pada tabel PostgreSQL `simpul.token_magma` (tanpa Redis).
- Penyimpanan cache respons API pada tabel PostgreSQL `simpul.cache_api` (tanpa Redis).
- Degradasi anggun (graceful fallback): bila jaringan ke MAGMA sedang tidak tersedia
  atau kredensial kosong, sistem tetap melayani data terbaru dari `simpul.gunung_api`.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from psycopg.types.json import Jsonb

from app.db import cache_get, cache_set, get_pool
from app.settings import Settings

logger = logging.getLogger("simpul.magma")

LEVEL_LABELS = {
    1: "Level I (Normal)",
    2: "Level II (Waspada)",
    3: "Level III (Siaga)",
    4: "Level IV (Awas)",
}

DEFAULT_RADIUS_BY_LEVEL = {
    1: 2.0,
    2: 4.0,
    3: 7.0,
    4: 10.0,
}


def parse_level_aktivitas(raw_status: Any) -> tuple[int, str]:
    if isinstance(raw_status, int) and 1 <= raw_status <= 4:
        return raw_status, LEVEL_LABELS[raw_status]
    text = str(raw_status or "").strip().lower()
    if "awas" in text or "iv" in text or text == "4":
        return 4, LEVEL_LABELS[4]
    if "siaga" in text or "iii" in text or text == "3":
        return 3, LEVEL_LABELS[3]
    if "waspada" in text or "ii" in text or text == "2":
        return 2, LEVEL_LABELS[2]
    return 1, LEVEL_LABELS[1]


def extract_radius_km(rekomendasi: str | None, level: int) -> float:
    if rekomendasi:
        matches = re.findall(r"(\d+(?:[.,]\d+)?)\s*km", rekomendasi.lower())
        if matches:
            values = [float(m.replace(",", ".")) for m in matches]
            bounded = [v for v in values if 0.5 <= v <= 30.0]
            if bounded:
                return max(bounded)
    return DEFAULT_RADIUS_BY_LEVEL.get(level, 3.0)


class MagmaClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base_url = settings.magma_base_url.rstrip("/")

    async def _get_stored_token(self) -> str | None:
        pool = get_pool()
        async with pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT access_token
                    FROM simpul.token_magma
                    WHERE provider = 'magma'
                      AND expires_at > NOW() + INTERVAL '2 minutes';
                    """
                )
                row = await cur.fetchone()
        return str(row["access_token"]) if row else None

    async def _save_token(self, access_token: str, token_type: str = "Bearer", ttl_seconds: int = 3600) -> None:
        pool = get_pool()
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=max(ttl_seconds, 60))
        async with pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO simpul.token_magma (provider, access_token, token_type, expires_at, diperbarui_pada)
                    VALUES ('magma', %s, %s, %s, NOW())
                    ON CONFLICT (provider) DO UPDATE SET
                        access_token = EXCLUDED.access_token,
                        token_type = EXCLUDED.token_type,
                        expires_at = EXCLUDED.expires_at,
                        diperbarui_pada = NOW();
                    """,
                    (access_token, token_type, expires_at),
                )
            await conn.commit()

    async def ensure_token(self, client: httpx.AsyncClient) -> str | None:
        """Mengambil token dari PostgreSQL atau login ulang ke MAGMA API bila kredensial tersedia."""
        existing = await self._get_stored_token()
        if existing:
            return existing

        if not (self.settings.magma_api_username and self.settings.magma_api_password):
            return None

        login_url = f"{self.base_url}/api/login"
        try:
            resp = await client.post(
                login_url,
                json={
                    "username": self.settings.magma_api_username,
                    "password": self.settings.magma_api_password,
                },
                timeout=self.settings.magma_timeout_seconds,
            )
            resp.raise_for_status()
            data = resp.json()
            token = data.get("token") or data.get("access_token")
            expires_in = int(data.get("expires_in", 3600))
            if token:
                await self._save_token(str(token), ttl_seconds=expires_in)
                return str(token)
        except Exception as exc:
            logger.warning("Autentikasi ke MAGMA API gagal (%s); beralih ke mode publik/lokal.", exc)
        return None

    async def fetch_volcanoes_upstream(self) -> list[dict[str, Any]]:
        """Mengambil data daftar gunung api dari MAGMA Indonesia dengan cache PostgreSQL."""
        cache_key = "magma:gunung_api:list"
        cached = await cache_get(cache_key)
        if cached and isinstance(cached.get("payload"), list):
            return cached["payload"]

        headers: dict[str, str] = {"Accept": "application/json", "User-Agent": "SIMPUL-WebGIS/1.0"}
        async with httpx.AsyncClient(timeout=self.settings.magma_timeout_seconds, follow_redirects=True) as client:
            token = await self.ensure_token(client)
            if token:
                headers["Authorization"] = f"Bearer {token}"

            # Coba endpoint JSON resmi MAGMA Indonesia (v1/home atau v1/gunung-api)
            candidate_urls = [
                f"{self.base_url}/api/v1/gunung-api",
                f"{self.base_url}/v1/gunung-api/tingkat-aktivitas?format=json",
            ]
            for url in candidate_urls:
                try:
                    resp = await client.get(url, headers=headers)
                    if resp.status_code == 200:
                        body = resp.json()
                        items = body.get("data", body) if isinstance(body, dict) else body
                        if isinstance(items, list) and items:
                            await cache_set(cache_key, items, ttl_seconds=self.settings.magma_cache_ttl_seconds)
                            return items
                except Exception as exc:
                    logger.debug("Endpoint MAGMA %s tidak dapat diakses: %s", url, exc)

        return []

    def _normalize_record(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        kode = str(raw.get("ga_code") or raw.get("kode_gunung") or raw.get("code") or "").strip().upper()
        nama = str(raw.get("ga_nama_gapi") or raw.get("nama") or raw.get("name") or "").strip()
        lon = raw.get("ga_lon_gapi") or raw.get("lon") or raw.get("longitude")
        lat = raw.get("ga_lat_gapi") or raw.get("lat") or raw.get("latitude")
        if not kode or not nama or lon is None or lat is None:
            return None

        level, status_label = parse_level_aktivitas(
            raw.get("ga_status") or raw.get("level_aktivitas") or raw.get("status_aktivitas")
        )
        rekomendasi = str(raw.get("rekomendasi") or raw.get("ga_rekomendasi") or "").strip() or None
        radius_km = float(raw.get("radius_bahaya_km") or extract_radius_km(rekomendasi, level))
        elev = raw.get("ga_elev_gapi") or raw.get("elevasi_mdpl")

        return {
            "kode_gunung": kode,
            "nama": nama if nama.lower().startswith("gunung") else f"Gunung {nama}",
            "provinsi": str(raw.get("ga_prov_gapi") or raw.get("provinsi") or ""),
            "kabupaten": str(raw.get("ga_kab_gapi") or raw.get("kabupaten") or ""),
            "elevasi_mdpl": int(float(elev)) if elev is not None and str(elev).strip() else None,
            "level_aktivitas": level,
            "status_aktivitas": status_label,
            "radius_bahaya_km": radius_km,
            "rekomendasi": rekomendasi,
            "laporan_terakhir": str(raw.get("laporan_terakhir") or raw.get("ga_keterangan") or "").strip() or None,
            "lon": float(lon),
            "lat": float(lat),
            "payload_mentah": raw,
        }

    async def sync_to_postgis(self) -> dict[str, Any]:
        """Menyinkronkan data gunung api MAGMA ke `simpul.gunung_api`."""
        upstream_items = await self.fetch_volcanoes_upstream()
        if not upstream_items:
            logger.info("Sinkronisasi MAGMA: tidak ada pembaruan upstream (mode offline/fallback lokal aktif).")
            return {"status": "fallback_local", "updated": 0, "synced_at": datetime.now(timezone.utc).isoformat()}

        normalized = [rec for raw in upstream_items if (rec := self._normalize_record(raw)) is not None]
        if not normalized:
            return {"status": "empty_normalized", "updated": 0, "synced_at": datetime.now(timezone.utc).isoformat()}

        pool = get_pool()
        async with pool.connection() as conn:
            async with conn.cursor() as cur:
                for rec in normalized:
                    await cur.execute(
                        """
                        INSERT INTO simpul.gunung_api (
                            kode_gunung, nama, provinsi, kabupaten, elevasi_mdpl,
                            level_aktivitas, status_aktivitas, radius_bahaya_km,
                            rekomendasi, laporan_terakhir, waktu_laporan, sumber,
                            payload_mentah, geom, diperbarui_pada
                        ) VALUES (
                            %(kode_gunung)s, %(nama)s, %(provinsi)s, %(kabupaten)s, %(elevasi_mdpl)s,
                            %(level_aktivitas)s, %(status_aktivitas)s, %(radius_bahaya_km)s,
                            %(rekomendasi)s, %(laporan_terakhir)s, NOW(), 'MAGMA Indonesia',
                            %(payload_mentah)s, ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326), NOW()
                        )
                        ON CONFLICT (kode_gunung) DO UPDATE SET
                            nama = EXCLUDED.nama,
                            provinsi = COALESCE(NULLIF(EXCLUDED.provinsi, ''), simpul.gunung_api.provinsi),
                            kabupaten = COALESCE(NULLIF(EXCLUDED.kabupaten, ''), simpul.gunung_api.kabupaten),
                            elevasi_mdpl = COALESCE(EXCLUDED.elevasi_mdpl, simpul.gunung_api.elevasi_mdpl),
                            level_aktivitas = EXCLUDED.level_aktivitas,
                            status_aktivitas = EXCLUDED.status_aktivitas,
                            radius_bahaya_km = EXCLUDED.radius_bahaya_km,
                            rekomendasi = COALESCE(EXCLUDED.rekomendasi, simpul.gunung_api.rekomendasi),
                            laporan_terakhir = COALESCE(EXCLUDED.laporan_terakhir, simpul.gunung_api.laporan_terakhir),
                            waktu_laporan = NOW(),
                            sumber = 'MAGMA Indonesia',
                            payload_mentah = EXCLUDED.payload_mentah,
                            geom = EXCLUDED.geom,
                            diperbarui_pada = NOW();
                        """,
                        {**rec, "payload_mentah": Jsonb(rec["payload_mentah"])},
                    )
            await conn.commit()

        logger.info("Sinkronisasi MAGMA berhasil memperbarui %d gunung api.", len(normalized))
        return {"status": "synced", "updated": len(normalized), "synced_at": datetime.now(timezone.utc).isoformat()}
