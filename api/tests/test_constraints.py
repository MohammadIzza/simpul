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
    from app.graf import RoadGraphEngine
except ImportError:
    RoadGraphEngine = None  # type: ignore[assignment]

from app.skor import (
    classify_kerentanan,
    hitung_skor_bahaya_gunung,
    hitung_skor_kerentanan_ruas,
    hitung_skor_skenario_simulasi,
)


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


class ScoringAndGraphLogicTests(unittest.TestCase):
    """Menguji akurasi mesin skor dan simulasi keterputusan graf NetworkX."""

    def test_vulnerability_scoring_bounds_and_monotonicity(self) -> None:
        rendah = hitung_skor_kerentanan_ruas(
            jiwa_terisolasi=0,
            total_populasi_aoi=50000,
            delta_jarak_rata_m=200.0,
            is_jembatan_kritis=False,
            is_jembatan_fisik=False,
            betweenness_norm=10.0,
            jarak_gunung_m=30000.0,
            radius_bahaya_km=3.0,
            level_aktivitas=1,
        )
        kritis = hitung_skor_kerentanan_ruas(
            jiwa_terisolasi=18000,
            total_populasi_aoi=50000,
            delta_jarak_rata_m=9000.0,
            is_jembatan_kritis=True,
            is_jembatan_fisik=True,
            betweenness_norm=95.0,
            jarak_gunung_m=2500.0,
            radius_bahaya_km=7.0,
            level_aktivitas=4,
        )
        self.assertGreaterEqual(rendah.skor_total, 0.0)
        self.assertLessEqual(kritis.skor_total, 100.0)
        self.assertGreater(kritis.skor_total, rendah.skor_total)
        self.assertEqual(kritis.kelas, "kritis")
        self.assertEqual(classify_kerentanan(10.0), "rendah")
        self.assertEqual(classify_kerentanan(35.0), "sedang")
        self.assertEqual(classify_kerentanan(60.0), "tinggi")
        self.assertEqual(classify_kerentanan(85.0), "kritis")

    def test_volcano_hazard_score_decays_with_distance(self) -> None:
        near = hitung_skor_bahaya_gunung(1500.0, radius_bahaya_km=5.0, level_aktivitas=3)
        far = hitung_skor_bahaya_gunung(12000.0, radius_bahaya_km=5.0, level_aktivitas=3)
        self.assertGreater(near, far)
        self.assertEqual(hitung_skor_bahaya_gunung(None), 0.0)

    def test_scenario_simulation_score_range(self) -> None:
        res = hitung_skor_skenario_simulasi(
            jiwa_terisolasi=5000,
            jiwa_terdampak_detour=3000,
            total_populasi_aoi=20000,
            fasilitas_terputus=2,
            delta_jarak_rata_m=4500.0,
            tambahan_komponen_terpisah=1,
        )
        self.assertGreater(res["skor_dampak_skenario"], 0.0)
        self.assertLessEqual(res["skor_dampak_skenario"], 100.0)

    @unittest.skipIf(RoadGraphEngine is None, "networkx belum terpasang di lingkungan host (jalankan di kontainer api)")
    def test_graph_bridge_disruption_isolates_village_and_redundant_edge_causes_detour(self) -> None:
        # Topologi:
        #   Node 1 (Desa Utara) --[ruas 10, jembatan kritis]--> Node 2 --[ruas 11, 1000m]--> Node 3 (Evakuasi)
        #                                                        \--[ruas 12, 2000m]--> Node 4 --[ruas 13, 2000m]--> Node 3
        engine = RoadGraphEngine()
        engine.load_from_records(
            nodes=[
                {"node_id": 1, "lon": 110.45, "lat": -7.58, "is_evakuasi": False},
                {"node_id": 2, "lon": 110.45, "lat": -7.60, "is_evakuasi": False},
                {"node_id": 3, "lon": 110.45, "lat": -7.62, "is_evakuasi": True},
                {"node_id": 4, "lon": 110.47, "lat": -7.61, "is_evakuasi": False},
            ],
            edges=[
                {"ruas_id": 10, "u_node": 1, "v_node": 2, "nama": "Jembatan Kritis Utara", "panjang_m": 1500.0},
                {"ruas_id": 11, "u_node": 2, "v_node": 3, "nama": "Koridor Utama", "panjang_m": 1000.0},
                {"ruas_id": 12, "u_node": 2, "v_node": 4, "nama": "Alternatif Timur A", "panjang_m": 2000.0},
                {"ruas_id": 13, "u_node": 4, "v_node": 3, "nama": "Alternatif Timur B", "panjang_m": 2000.0},
            ],
            villages=[
                {"desa_id": "D1", "nama": "Desa Utara", "kecamatan": "Cangkringan", "populasi": 4000, "simpul_terdekat": 1},
                {"desa_id": "D2", "nama": "Desa Tengah", "kecamatan": "Cangkringan", "populasi": 3000, "simpul_terdekat": 2},
            ],
            facilities=[
                {"fasilitas_id": 1, "nama": "Barak Evakuasi Selatan", "kategori": "evakuasi", "simpul_terdekat": 3},
            ],
        )

        # Ruas 10 harus terdeteksi sebagai jembatan kritis
        self.assertIn(10, engine.bridge_ruas_ids)
        self.assertNotIn(11, engine.bridge_ruas_ids)

        # Putus ruas 10 -> Desa Utara (4000 jiwa) terisolasi total
        sim_bridge = engine.simulate_disruption([10])
        self.assertEqual(sim_bridge["ringkasan"]["desa_terisolasi"], 1)
        self.assertEqual(sim_bridge["ringkasan"]["jiwa_terisolasi"], 4000)

        # Putus ruas 11 -> tidak ada yang terisolasi, tetapi Desa Utara & Tengah detour +3000m (4000m vs 1000m)
        sim_detour = engine.simulate_disruption([11])
        self.assertEqual(sim_detour["ringkasan"]["desa_terisolasi"], 0)
        self.assertEqual(sim_detour["ringkasan"]["desa_terdampak_detour"], 2)
        self.assertAlmostEqual(sim_detour["ringkasan"]["delta_jarak_rata_m"], 3000.0, places=1)


if __name__ == "__main__":
    unittest.main()
