"""
Pengujian kendala arsitektur, kepatuhan 100% open-source, serta logika graf & skor SIMPUL.

Dapat dijalankan via:
    python -m unittest discover -s api/tests -p "test_*.py"
atau (jika pytest terpasang):
    pytest api/tests/test_constraints.py -v
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
API_DIR = ROOT_DIR / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

try:
    from app.graf import GrafJalan, dijkstra_berlabel
except ImportError:  # networkx belum terpasang di host
    GrafJalan = None  # type: ignore[assignment]

from app.skor import KomponenRuas, hitung_skor, normalisasi_bobot, radius_rekomendasi_km


class ArchitectureConstraintTests(unittest.TestCase):
    """Memastikan seluruh kendala arsitektur SIMPUL terpenuhi secara ketat."""

    def test_no_redis_dependency_anywhere(self) -> None:
        compose = (ROOT_DIR / "docker-compose.yml").read_text(encoding="utf-8").lower()
        api_reqs = (API_DIR / "requirements.txt").read_text(encoding="utf-8").lower()

        self.assertNotIn("image: redis", compose, "Redis dilarang; cache & token wajib memakai PostgreSQL.")
        self.assertNotRegex(api_reqs, r"(^|\n)\s*redis\b", "Paket Python redis dilarang.")

    def test_etl_dockerfile_is_debian_not_alpine_and_has_osmium(self) -> None:
        etl_dockerfile = (ROOT_DIR / "etl" / "Dockerfile").read_text(encoding="utf-8")
        from_lines = [
            line.strip().lower()
            for line in etl_dockerfile.splitlines()
            if line.strip().upper().startswith("FROM ")
        ]
        self.assertTrue(from_lines, "Dockerfile ETL wajib memiliki instruksi FROM.")
        self.assertIn("from python:3.12-slim", from_lines)
        for line in from_lines:
            self.assertNotIn("alpine", line, "Kontainer ETL dilarang berbasis Alpine.")
        self.assertIn("osmium-tool", etl_dockerfile)

    def test_etl_requirements_contains_required_packages(self) -> None:
        etl_reqs = (ROOT_DIR / "etl" / "requirements.txt").read_text(encoding="utf-8")
        for pkg in (
            "pyrosm==0.29.1",
            "osmnx",
            "geopandas>=1.0",
            "shapely>=2.0",
            "rasterio",
            "sqlalchemy",
            "geoalchemy2",
            "networkx",
            "psycopg[binary]",
        ):
            self.assertIn(pkg, etl_reqs)

    def test_api_container_has_single_worker_and_no_host_port_exposure(self) -> None:
        api_dockerfile = (API_DIR / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("--workers", api_dockerfile)
        self.assertIn("1", api_dockerfile)

        compose = (ROOT_DIR / "docker-compose.yml").read_text(encoding="utf-8")
        api_block_match = re.search(r"(?ms)^  api:\n(.*?)(?=^  \w+:|\Z)", compose)
        self.assertIsNotNone(api_block_match, "Service `api` wajib ada di docker-compose.yml.")
        api_block = api_block_match.group(1)
        self.assertNotIn("ports:", api_block, "Kontainer `api` tidak boleh mengekspos port ke host luar.")
        self.assertIn("expose:", api_block)

    def test_etl_uses_docker_compose_profile(self) -> None:
        compose = (ROOT_DIR / "docker-compose.yml").read_text(encoding="utf-8")
        etl_block_match = re.search(r"(?ms)^  etl:\n(.*?)(?=^networks:|\Z)", compose)
        self.assertIsNotNone(etl_block_match)
        etl_block = etl_block_match.group(1)
        self.assertIn("profiles:", etl_block)
        self.assertIn("- etl", etl_block)

    def test_schema_uses_simpul_epsg4326_mvt_and_pg_cache_tables(self) -> None:
        sql = (ROOT_DIR / "db" / "init" / "001_schema.sql").read_text(encoding="utf-8")
        self.assertIn("CREATE SCHEMA IF NOT EXISTS simpul", sql)
        self.assertIn("4326", sql)
        self.assertIn("ST_AsMVT", sql)
        self.assertIn("simpul.token_magma", sql)
        self.assertIn("simpul.cache_api", sql)

    def test_nginx_supports_pmtiles_range_requests_and_reverse_proxy(self) -> None:
        nginx_conf = (ROOT_DIR / "web" / "nginx.conf").read_text(encoding="utf-8")
        self.assertIn("proxy_pass http://api:8000", nginx_conf)
        self.assertIn("/api", nginx_conf)
        self.assertIn("/tiles", nginx_conf)
        self.assertIn("Accept-Ranges", nginx_conf)
        self.assertIn(".pmtiles", nginx_conf)


class OfflineFrontendTests(unittest.TestCase):
    """Frontend tidak boleh memanggil CDN/tile server luar maupun MAGMA saat runtime."""

    def test_frontend_tanpa_url_eksternal_runtime(self) -> None:
        web = ROOT_DIR / "web"
        izin = ("https://www.openstreetmap.org/copyright", "https://magma.esdm.go.id")
        for f in [web / "index.html", web / "main.js", web / "styles.css"]:
            teks = f.read_text(encoding="utf-8")
            for url in re.findall(r"https?://[^\s\"'`<>)]+", teks):
                self.assertTrue(url.startswith(izin), f"{f.name} memuat URL eksternal: {url}")

    def test_frontend_tidak_memuat_kredensial_magma(self) -> None:
        web = ROOT_DIR / "web"
        for f in [web / "index.html", web / "main.js"]:
            teks = f.read_text(encoding="utf-8").lower()
            for terlarang in ("vsi.esdm.go.id", "secret_key", "app_id", "magma_secret"):
                self.assertNotIn(terlarang, teks)

    def test_nginx_csp_connect_self_dan_vendor_lokal(self) -> None:
        conf = (ROOT_DIR / "web" / "nginx.conf").read_text(encoding="utf-8")
        self.assertIn("Content-Security-Policy", conf)
        self.assertIn("connect-src 'self'", conf)
        for f in ("maplibre/maplibre-gl.js", "pmtiles/pmtiles.js", "protomaps/basemaps.js"):
            self.assertTrue((ROOT_DIR / "web" / "vendor" / f).exists(), f)


class SkorTests(unittest.TestCase):
    def test_bobot_dinormalisasi_dan_negatif_ditolak(self) -> None:
        b = normalisasi_bobot({"pop": 2, "faskes": 0, "bahaya": 0, "detour": 0, "jembatan": 0})
        self.assertAlmostEqual(b["pop"], 1.0)
        with self.assertRaises(ValueError):
            normalisasi_bobot({"pop": -1})

    def test_skor_minmax_log_dan_urutan(self) -> None:
        rows = [
            KomponenRuas(1, P=10000, F_per_jenis={"rumah_sakit": 3}, H=1.0, D=0, J=1),
            KomponenRuas(2, P=100, F_per_jenis={}, H=0.0, D=50, J=0),
            KomponenRuas(3, P=0, F_per_jenis={}, H=0.0, D=0, J=0),
        ]
        hasil = hitung_skor(rows)
        self.assertEqual([h["ruas_id"] for h in hasil], [1, 2, 3])
        self.assertAlmostEqual(hasil[0]["komponen"]["pop"], 1.0)
        self.assertEqual(hasil[-1]["skor"], 0.0)
        for h in hasil:
            self.assertTrue(0.0 <= h["skor"] <= 1.0)
        # Logaritma: P=100 tidak tertekan mendekati nol oleh P=10000
        self.assertGreater(hasil[1]["komponen"]["pop"], 0.4)

    def test_semua_nilai_sama_dinormalisasi_nol(self) -> None:
        hasil = hitung_skor([KomponenRuas(i, P=5, F_per_jenis={}, H=0, D=0, J=0) for i in range(3)])
        self.assertTrue(all(h["komponen"]["pop"] == 0.0 for h in hasil))

    def test_radius_rekomendasi(self) -> None:
        teks = ("Potensi bahaya berupa guguran lava sejauh maksimal 7 km ke arah barat daya. "
                "Masyarakat tidak beraktivitas dalam radius 3 km dari puncak.")
        self.assertEqual(radius_rekomendasi_km(teks, 3), 3.0)
        self.assertEqual(radius_rekomendasi_km("tidak boleh mendekati dalam jarak 5 km", 2), 5.0)
        self.assertEqual(radius_rekomendasi_km(None, 1), 0.0)


@unittest.skipIf(GrafJalan is None, "networkx belum terpasang (jalankan di kontainer api)")
class GrafTests(unittest.TestCase):
    """
    Topologi uji (waktu tempuh detik):

        [RS]1 ──10── 2 ──10── 3 ──(r4, 10)── 4 ──(r5, 5)── 5 [desa B]
                     │        │
                     └──30────┘   (r2 jalur memutar 2–3)
        r6 dan r7 paralel antara 4 dan 6 [desa C, puskesmas]
    """

    def setUp(self) -> None:
        ruas = [(1, 1, 2, 10.0), (2, 2, 3, 30.0), (3, 2, 3, 10.0) , (4, 3, 4, 10.0), (5, 4, 5, 5.0),
                (6, 4, 6, 8.0), (7, 4, 6, 12.0)]
        # ruas 2 dan 3 paralel pada sisi (2,3) → sisi itu bukan bridge
        titik = [
            {"id": 1, "kode_desa": "A", "populasi": 100, "node_id": 1, "jarak_snap_m": 0},
            {"id": 2, "kode_desa": "B", "populasi": 400, "node_id": 5, "jarak_snap_m": 0},
            {"id": 3, "kode_desa": "C", "populasi": 300, "node_id": 6, "jarak_snap_m": 0},
            {"id": 4, "kode_desa": "B", "populasi": 50, "node_id": None, "jarak_snap_m": 3000,
             "tanpa_akses_jalan": True},
        ]
        fas = [
            {"id": 10, "jenis": "rumah_sakit", "nama": "RS 1", "node_id": 1, "bobot_kritis": 3},
            {"id": 11, "jenis": "puskesmas", "nama": "PKM 6", "node_id": 6, "bobot_kritis": 2},
        ]
        desa = [{"kode_desa": k, "nama": f"Desa {k}", "penduduk": p} for k, p in (("A", 100), ("B", 450), ("C", 300))]
        self.g = GrafJalan("uji").bangun(ruas, titik, fas, desa)

    def test_dijkstra_berlabel(self) -> None:
        jarak, label = dijkstra_berlabel(self.g.G, {1: 10})
        self.assertEqual(jarak[5], 35.0)  # 10 + 10 (ruas paralel terpendek) + 10 + 5
        self.assertEqual(label[5], 10)

    def test_bridge_mengabaikan_sisi_paralel(self) -> None:
        self.assertTrue(self.g.is_graph_bridge(1))
        self.assertTrue(self.g.is_graph_bridge(5))
        self.assertFalse(self.g.is_graph_bridge(3))  # sisi (2,3) punya dua ruas
        self.assertFalse(self.g.is_graph_bridge(6))  # sisi (4,6) punya dua ruas
        self.assertEqual(self.g.desa["B"].penduduk_tanpa_akses_jalan, 50)

    def test_simulasi_bridge_mengisolasi_desa(self) -> None:
        h = self.g.simulasi(5, ["rumah_sakit", "puskesmas"])
        self.assertEqual(h["ringkasan"]["penduduk_terisolasi"], 400)
        self.assertEqual(h["ringkasan"]["desa_terisolasi_penuh"], 1)
        self.assertEqual(h["desa"][0]["kehilangan_akses_ke"], ["rumah_sakit", "puskesmas"])
        self.assertEqual({f["id"] for f in h["fasilitas_kehilangan_pengguna"]}, {10, 11})

    def test_simulasi_simetris_sisi_besar_kehilangan_rs(self) -> None:
        # Putus ruas 1: sisi kecil {1} memuat satu-satunya RS → sisi besar kehilangan akses RS
        h = self.g.simulasi(1, ["rumah_sakit"])
        self.assertEqual(h["ringkasan"]["penduduk_terisolasi"], 100)
        self.assertEqual(h["akses_per_jenis"]["rumah_sakit"]["penduduk_tanpa_akses"], 400 + 300)
        self.assertEqual(h["fasilitas_terputus"][0]["id"], 10)

    def test_simulasi_ruas_paralel_menaikkan_waktu(self) -> None:
        h = self.g.simulasi(3, ["rumah_sakit"])  # ruas tercepat 2–3 putus, tersisa ruas 2 (30 s)
        self.assertEqual(h["ringkasan"]["penduduk_terisolasi"], 0)
        a = h["akses_per_jenis"]["rumah_sakit"]
        self.assertEqual(a["penduduk_tanpa_akses"], 0)
        self.assertAlmostEqual(a["tambahan_waktu_rata2_s"], 20.0)
        self.assertEqual(a["penduduk_waktu_bertambah"], 700)

    def test_pra_hitung_sama_dengan_simulasi(self) -> None:
        dampak, komp = self.g.pra_hitung_bridge()
        for rid in (1, 4, 5):
            sim = self.g.simulasi(rid, ["rumah_sakit", "puskesmas"])
            self.assertAlmostEqual(dampak[rid]["populasi_terisolasi"], sim["ringkasan"]["penduduk_terisolasi"])
            for j in ("rumah_sakit", "puskesmas"):
                self.assertAlmostEqual(dampak[rid]["populasi_tanpa_faskes"].get(j, 0),
                                       sim["akses_per_jenis"][j]["penduduk_tanpa_akses"])
        self.assertEqual(dampak[1]["fasilitas_terputus"], {"rumah_sakit": 3})
        self.assertNotIn(3, dampak)
        self.assertEqual(komp[2], komp[3])  # sisi paralel → satu komponen 2-edge-connected

    def test_akses_dasar_desa(self) -> None:
        akses = {(a["kode_desa"], a["jenis"]): a for a in self.g.akses_dasar_desa()}
        self.assertAlmostEqual(akses[("B", "rumah_sakit")]["waktu_rata2_s"], 35.0)
        self.assertEqual(akses[("B", "rumah_sakit")]["porsi_dalam_ambang"], 1.0)


if __name__ == "__main__":
    unittest.main()
