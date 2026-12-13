"""Utilitas bersama ETL SIMPUL: konfigurasi, koneksi PostGIS, COPY cepat, atribusi dataset."""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, Iterable

import psycopg

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
WORK_DIR = DATA_DIR / "work"
WORK_DIR.mkdir(parents=True, exist_ok=True)

PG_DSN = os.environ.get("PG_DSN", "postgresql://simpul:simpul_dev_password@db:5432/simpul")
OSM_PBF_FILE = Path(os.environ.get("OSM_PBF_FILE", DATA_DIR / "raw/java.osm.pbf"))
DESA_FILE = Path(os.environ.get("DESA_FILE", DATA_DIR / "raw/idn_admin_boundaries.gdb"))
WORLDPOP_FILE = Path(os.environ.get("WORLDPOP_FILE", DATA_DIR / "raw/worldpop_idn_2026.tif"))
AOI_CONFIG = Path(os.environ.get("AOI_CONFIG", Path(__file__).with_name("aoi.json")))
AOI_PBF = WORK_DIR / "aoi.osm.pbf"
AOI_POLY = WORK_DIR / "aoi_buffer.geojson"

# Proyeksi metrik untuk buffer & agregasi (UTM 49S mencakup Jawa Tengah–Timur)
CRS_METRIK = "EPSG:32749"
BUFFER_AOI_M = 10_000          # AOI diperlebar 10 km agar desa tepi tidak tampak terisolasi
JARAK_SNAP_MAKS_M = 2_000      # titik lebih jauh dari ini = tanpa akses jalan [ASUMSI]


def log(nama: str) -> logging.Logger:
    logging.basicConfig(level=logging.INFO, format=f"%(asctime)s [{nama}] %(levelname)s %(message)s",
                        stream=sys.stdout)
    return logging.getLogger(nama)


def aoi_config() -> list[dict[str, Any]]:
    return json.loads(AOI_CONFIG.read_text(encoding="utf-8"))


def connect() -> psycopg.Connection:
    return psycopg.connect(PG_DSN)


def copy_rows(cur: psycopg.Cursor, table: str, columns: list[str], rows: Iterable[tuple]) -> int:
    n = 0
    with cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as cp:
        for r in rows:
            cp.write_row(r)
            n += 1
    return n


def catat_dataset(cur: psycopg.Cursor, nama: str, url: str, lisensi: str, versi: str, catatan: str = "") -> None:
    cur.execute(
        """
        INSERT INTO simpul.meta_dataset (nama, url_sumber, lisensi, versi, diunduh_pada, catatan)
        VALUES (%s, %s, %s, %s, NOW(), %s)
        ON CONFLICT (nama) DO UPDATE SET url_sumber = EXCLUDED.url_sumber, lisensi = EXCLUDED.lisensi,
            versi = EXCLUDED.versi, diunduh_pada = NOW(), catatan = EXCLUDED.catatan;
        """,
        (nama, url, lisensi, versi, catatan),
    )


def snap_ke_node(cur: psycopg.Cursor, table: str, flag_tanpa_akses: bool = False) -> None:
    """Snap KNN setiap titik ke node jalan terdekat (index GIST, operator <->)."""
    extra = f", tanpa_akses_jalan = (d.jarak > {JARAK_SNAP_MAKS_M})" if flag_tanpa_akses else ""
    cur.execute(
        f"""
        UPDATE {table} t
        SET node_id = d.node_id, jarak_snap_m = d.jarak {extra}
        FROM (
            SELECT t2.id, n.node_id, ST_Distance(t2.geom::geography, n.geom::geography) AS jarak
            FROM {table} t2
            CROSS JOIN LATERAL (
                SELECT node_id, geom FROM simpul.node_jalan ORDER BY geom <-> t2.geom LIMIT 1
            ) n
        ) d
        WHERE d.id = t.id;
        """
    )


def _kolom(cols: list[str], *pola: str) -> str:
    import re

    for p in pola:
        for c in cols:
            if re.fullmatch(p, c, flags=re.I):
                return c
    raise KeyError(f"kolom {pola} tidak ditemukan di {cols}")


def baca_admin(level: int, kabupaten: list[str] | None = None):
    """
    Baca batas administrasi COD-AB (OCHA/BPS) level 2 (kabupaten) atau 4 (desa).
    Nama layer dan kolom dideteksi otomatis (adm{level}_name/_en, adm{level}_pcode).
    """
    import re

    import geopandas as gpd
    import pyogrio

    layers = [str(n) for n, *_ in pyogrio.list_layers(DESA_FILE)]
    cocok = [n for n in layers if re.search(rf"adm(in)?_?{level}(?!\d)", n, re.I)
             and not re.search(r"line|pt|point|label|em", n, re.I)]
    if not cocok:
        raise RuntimeError(f"layer admin level {level} tidak ditemukan di {DESA_FILE}: {layers}")
    layer = sorted(cocok, key=len)[0]
    gdf = gpd.read_file(DESA_FILE, layer=layer)
    cols = list(gdf.columns)
    out = gdf.rename(
        columns={
            _kolom(cols, rf"adm{level}_name", rf"adm{level}_en", rf"adm{level}_name1"): "nama",
            _kolom(cols, rf"adm{level}_pcode"): "pcode",
            _kolom(cols, r"adm2_name", r"adm2_en"): "kabupaten",
            _kolom(cols, r"adm1_name", r"adm1_en"): "provinsi",
        }
    )
    if level >= 3:
        out = out.rename(columns={_kolom(cols, r"adm3_name", r"adm3_en"): "kecamatan"})
    if kabupaten:
        out = out[out["kabupaten"].isin(kabupaten)]
    return out.to_crs(4326)
