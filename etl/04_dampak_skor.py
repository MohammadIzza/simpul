"""
ETL 04 — Pra-hitung dampak & skor (Langkah 3, 5, 6).

Algoritma graf hanya ada di satu tempat (`api/app/graf.py`). Skrip ini meminta API
memuat ulang graf dari PostGIS dan menjalankan job analisis, lalu menunggu hingga selesai.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

from common import connect, log

logger = log("ETL-04")
API = os.environ.get("API_URL", "http://api:8000")
TOKEN = os.environ.get("ADMIN_TOKEN", "")


def panggil(method: str, path: str) -> dict:
    req = urllib.request.Request(f"{API}{path}", method=method, headers={"X-Admin-Token": TOKEN})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())["data"]


def main() -> None:
    job = panggil("POST", "/api/admin/hitung-ulang")
    logger.info("Job analisis %s dimulai.", job["job_id"])
    tahap_lama = None
    while True:
        time.sleep(5)
        j = panggil("GET", f"/api/admin/job/{job['job_id']}")
        if j["tahap"] != tahap_lama:
            logger.info("… %s", j["tahap"] or j["status"])
            tahap_lama = j["tahap"]
        if j["status"] == "selesai":
            logger.info("Selesai: %s", json.dumps(j["ringkasan"], ensure_ascii=False, default=str))
            # Statistik planner diperbarui agar query tile memakai indeks spasial (tanpa ini tile > 30 s)
            with connect() as conn:
                conn.autocommit = True
                conn.execute("VACUUM ANALYZE;")
            logger.info("VACUUM ANALYZE selesai.")
            return
        if j["status"] == "gagal":
            logger.error("Job gagal: %s", j["galat"])
            sys.exit(1)


if __name__ == "__main__":
    main()
