"""
Uji aturan panitia MAGMA API Hackathon pada klien `app.magma_client`.

Jalankan di kontainer api (butuh httpx & psycopg):
    docker compose exec api python -m unittest tests.test_magma -v
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import httpx  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from app import magma_client as mc  # noqa: E402
from app.settings import Settings  # noqa: E402


def _settings(**kw) -> Settings:
    return Settings(magma_base_url="https://contoh.invalid/data", **kw)


class AllowlistTests(unittest.IsolatedAsyncioTestCase):
    async def test_endpoint_di_luar_allowlist_ditolak(self) -> None:
        client = mc.MagmaClient(_settings())
        with self.assertRaises(ValueError):
            await client._call("sembarang")

    def test_allowlist_hanya_path_dokumentasi_resmi(self) -> None:
        resmi = {
            "/api/login/stakeholder",
            "/api/v2/volcano/list",
            "/api/v2/volcano/list/status",
            "/api/v2/volcano/var",
        }
        self.assertEqual({path for _, path in mc.MAGMA_ENDPOINTS.values()}, resmi)


class LogTests(unittest.TestCase):
    def test_log_httpx_tidak_mencatat_url_berkredensial(self) -> None:
        import logging

        from app import main  # noqa: F401  (konfigurasi logger dipasang saat impor)

        for nama in ("httpx", "httpcore"):
            self.assertGreaterEqual(logging.getLogger(nama).level, logging.WARNING)


class RateLimitTests(unittest.IsolatedAsyncioTestCase):
    async def test_jeda_antar_panggilan_minimal_3_detik(self) -> None:
        waktu: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            waktu.append(time.monotonic())
            return httpx.Response(200, json=[])

        client = mc.MagmaClient(_settings(), transport=httpx.MockTransport(handler))
        for _ in range(3):
            await client._call("gunung_api_list", token="t")
        selisih = [b - a for a, b in zip(waktu, waktu[1:])]
        self.assertEqual(len(selisih), 2)
        for s in selisih:
            self.assertGreaterEqual(s, 2.99)

    def test_konfigurasi_interval_di_bawah_3_detik_ditolak(self) -> None:
        with self.assertRaises(ValidationError):
            _settings(magma_min_interval_seconds=1)

    async def test_429_tidak_diretry(self) -> None:
        hit = []

        def handler(request: httpx.Request) -> httpx.Response:
            hit.append(1)
            return httpx.Response(429, headers={"Retry-After": "3599"}, json={"message": "Login limit reached"})

        client = mc.MagmaClient(_settings(), transport=httpx.MockTransport(handler))
        with self.assertRaises(mc.MagmaRateLimited) as ctx:
            await client._call("login", params={"app_id": "a", "secret_key": "b"})
        self.assertEqual(ctx.exception.retry_after_s, 3599.0)
        self.assertEqual(len(hit), 1)


class StatusPersisTests(unittest.TestCase):
    LIST_ITEM = {
        "ga_code": "MER", "ga_nama_gapi": "Merapi", "ga_kab_gapi": "Sleman", "ga_prov_gapi": "DI Yogyakarta",
        "ga_elev_gapi": 2968.0, "ga_lat_gapi": -7.541, "ga_lon_gapi": 110.446, "ga_status": 3,
        "since": {"date": "2026-07-15", "timezone_type": 7, "timezone": "Asia/Jakarta"},
    }
    STATUS = {"latest": [{"level": 3, "status": "Level III (Siaga)", "jumlah": 1, "daftar_gunungapi": ["Merapi"]}]}
    VAR = [{"gunung_api": {"code": "MER"}, "laporan_terakhir": {
        "tanggal": "2026-12-12", "noticenumber": "202612122400",
        "rekomendasi": "Masyarakat agar tidak beraktivitas dalam radius 7 km dari puncak."}}]

    def _rec(self):
        return mc.normalize_record(self.LIST_ITEM, mc.build_status_labels(self.STATUS), mc.build_var_index(self.VAR))

    def test_nama_status_dan_rekomendasi_tidak_diubah(self) -> None:
        rec = self._rec()
        self.assertEqual(rec["nama"], "Merapi")
        self.assertEqual(rec["status_mentah"], "Level III (Siaga)")
        self.assertEqual(rec["rekomendasi"], self.VAR[0]["laporan_terakhir"]["rekomendasi"])
        self.assertEqual(rec["level_angka"], 3)

    def test_waktu_dari_magma(self) -> None:
        rec = self._rec()
        self.assertEqual(rec["berlaku_sejak"].isoformat(), "2026-07-15T00:00:00+07:00")
        # noticenumber 202612122400 = laporan 24 jam yang berakhir 13 Des 00:00 WIB
        self.assertEqual(rec["waktu_pembaruan_magma"].isoformat(), "2026-12-13T00:00:00+07:00")

    def test_parse_expired_at_token(self) -> None:
        self.assertEqual(mc.parse_expired_at("2028-04-09 00:00:00").isoformat(), "2028-04-10T00:00:00+00:00")


class SecretTidakDiKlienTests(unittest.TestCase):
    def test_frontend_tidak_memuat_url_atau_kredensial_magma(self) -> None:
        web = Path(__file__).resolve().parents[2] / "web"
        if not web.exists():
            self.skipTest("folder web tidak tersedia di kontainer api")
        for f in list(web.glob("*.js")) + list(web.glob("*.html")):
            teks = f.read_text(encoding="utf-8").lower()
            for terlarang in ("vsi.esdm.go.id", "secret_key", "app_id", "magma_secret"):
                self.assertNotIn(terlarang, teks, f"{f.name} memuat '{terlarang}'")


if __name__ == "__main__":
    unittest.main()
