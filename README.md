# SIMPUL — Sistem Analisis Keterputusan Jaringan Jalan & Integrasi Data Gunung Api MAGMA Indonesia

**SIMPUL** adalah aplikasi Web GIS **100% open-source dan gratis** untuk menganalisis kerentanan keterputusan jaringan jalan, dampak isolasi penduduk desa, rute evakuasi, serta paparan bahaya gunung api terintegrasi **MAGMA Indonesia (PVMBG / Badan Geologi ESDM)**.

Seluruh arsitektur berjalan mandiri menggunakan Docker Compose tanpa API berbayar, tanpa Redis, dan tanpa ketergantungan tile server eksternal saat runtime.

---

## Arsitektur Sistem

| Kontainer | Citra Dasar | Peran |
| :--- | :--- | :--- |
| **`db`** | `postgis/postgis:16-3.4` | PostgreSQL 16 + PostGIS 3.4 (skema `simpul`, SRID `EPSG:4326`), generator Vector Tile `ST_AsMVT`, serta penyimpan token & cache MAGMA (`simpul.token_magma`, `simpul.cache_api`). |
| **`api`** | `python:3.12-slim` | FastAPI + Uvicorn (`--workers 1`), `psycopg[binary,pool]`, graf jaringan jalan `networkx` di memori saat `lifespan`, klien `httpx` MAGMA, dan penjadwal `apscheduler`. **Tidak mengekspos port ke host.** |
| **`web`** | `nginx:1.27-alpine` | Frontend modular **MapLibre GL JS + PMTiles** (`/basemap/aoi.pmtiles` dengan dukungan HTTP Range Request tanpa gzip) serta reverse proxy untuk `/api` dan `/tiles` ke `http://api:8000`. |
| **`etl`** | `python:3.12-slim` (Debian) | Kontainer offline (`profiles: ["etl"]`) dengan `osmium-tool`, `pyrosm==0.29.1`, `osmnx`, `geopandas`, `rasterio`, `geoalchemy2`, dan `networkx`. |

---

## Mulai Cepat (Quick Start)

1. **Salin konfigurasi lingkungan:**
   ```bash
   cp .env.example .env
   ```
   Sesuaikan `POSTGRES_PASSWORD` dan `ADMIN_API_KEY` pada `.env`.

2. **Jalankan 3 kontainer runtime (`db`, `api`, `web`):**
   ```bash
   docker compose up -d --build
   ```
   Skema `db/init/001_schema.sql` otomatis membuat seluruh tabel, fungsi `simpul.generate_mvt`, dan memuat data demo awal kawasan **Gunung Merapi – Kabupaten Sleman** sehingga aplikasi langsung bisa diuji tanpa menunggu ETL penuh.

3. **Buka aplikasi Web GIS:**
   - Web GIS Interaktif: `http://localhost:8080`
   - Dokumentasi OpenAPI (Swagger): `http://localhost:8080/api/docs`
   - Health Check: `http://localhost:8080/api/health`

---

## Menyiapkan Basemap Lokal Protomaps (`aoi.pmtiles`)

Untuk menampilkan basemap vektor penuh secara 100% offline tanpa tile server eksternal, ekstrak area kajian (AOI) dari arsip open-source Protomaps menggunakan CLI `pmtiles`:

```bash
pmtiles extract https://build.protomaps.com/<tanggal>.pmtiles web/basemap/aoi.pmtiles \
  --bbox=110.20,-7.82,110.60,-7.45 \
  --maxzoom=15
```

Nginx telah dikonfigurasi pada `web/nginx.conf` untuk melayani `/basemap/aoi.pmtiles` dengan `Accept-Ranges: bytes` dan `gzip off`. Apabila `aoi.pmtiles` belum tersedia, frontend otomatis berjalan dalam mode vektor murni menggunakan layer PostGIS `ST_AsMVT`.

---

## Menjalankan Pipeline ETL Offline (`profiles: ["etl"]`)

Letakkan data spasial sumber Anda di folder `./data/`:
- `data/aoi.osm.pbf` — Ekstrak OpenStreetMap dari Geofabrik (misal `java-latest.osm.pbf`)
- `data/desa.geojson` — Poligon batas administrasi desa/kelurahan (`EPSG:4326`)
- `data/worldpop.tif` — Raster populasi WorldPop Indonesia (`100m`, GeoTIFF)
- `data/fasilitas.geojson` — *(Opsional)* Titik faskes, barak pengungsian, dan posko BPBD

Jalankan seluruh tahap ETL (`01_osm_graf.py` -> `04_dampak_skor.py`):

```bash
docker compose --profile etl run --rm etl
```

Atau jalankan tahap tertentu saja:
```bash
docker compose --profile etl run --rm etl python 04_dampak_skor.py
```

Setelah ETL selesai, muat ulang graf `networkx` di memori kontainer `api`:
```bash
curl -X POST http://localhost:8080/api/admin/reload-graf \
  -H "X-Admin-Key: <ADMIN_API_KEY>"
```

---

## Daftar Endpoint API Utama

| Metode | Endpoint | Fungsi |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Status kesehatan API, PostGIS, graf memori, dan APScheduler |
| `GET` | `/api/meta` | Metadata AOI, bbox, dan ringkasan statistik jaringan |
| `GET` | `/api/gunung-api` & `/api/gunung-api/{kode}` | Status gunung api MAGMA Indonesia & eksposur radius bahaya |
| `GET` | `/api/layers` & `/api/layers/{layer}.geojson` | Katalog layer MVT & ekspor GeoJSON |
| `GET` | `/tiles/{layer}/{z}/{x}/{y}.mvt` | Vector Tile langsung dari PostGIS `ST_AsMVT` |
| `GET` | `/api/desa` & `/api/desa/{id}/rute-evakuasi` | Data desa & rute evakuasi terpendek NetworkX |
| `GET` | `/api/ruas` & `/api/ruas/{id}` | Data ruas jalan, skor kerentanan, & pratinjau simulasi tunggal |
| `POST` | `/api/simulasi/keterputusan` | Simulasi pemutusan multi-ruas jalan secara real-time |
| `POST` | `/api/simulasi/radius-gunung` | Simulasi pemutusan seluruh ruas dalam radius bahaya gunung api |
| `GET` | `/api/prioritas/ruas` & `/api/prioritas/desa` | Peringkat prioritas mitigasi ruas kritis & desa rentan |
| `POST` | `/api/admin/sync-magma` | Sinkronisasi manual data MAGMA (butuh header `X-Admin-Key`) |
| `POST` | `/api/admin/reload-graf` | Muat ulang graf NetworkX dari PostGIS (`X-Admin-Key`) |
| `DELETE` | `/api/admin/cache` | Bersihkan cache tabel PostgreSQL `simpul.cache_api` (`X-Admin-Key`) |

---

## Pengujian Kendala & Logika

Jalankan pengujian unit untuk memastikan seluruh kendala arsitektur (tanpa Redis, ETL non-Alpine, `api` 1 worker tanpa port publik, Nginx Range Request) serta logika graf & skor berjalan akurat:

```bash
python -m unittest discover -s api/tests -p "test_*.py" -v
```
