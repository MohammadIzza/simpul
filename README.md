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

## Menyiapkan Basemap Lokal Protomaps (offline)

Frontend tidak memanggil CDN maupun tile server luar saat runtime (ditegakkan oleh header CSP `connect-src 'self'` di `web/nginx.conf`):
- Pustaka MapLibre GL JS 4.7.1, pmtiles 3.2.0, dan `@protomaps/basemaps` 5.7.2 disimpan di `web/vendor/` (BSD-3).
- Font Noto Sans (OFL) dan sprite ikon Protomaps juga di `web/vendor/`.
- Basemap vektor berasal dari dua arsip PMTiles turunan OpenStreetMap (ODbL) yang tidak di-commit (ukurannya besar):

| Berkas | Cakupan | Zoom | Ukuran |
| :--- | :--- | :--- | :--- |
| `web/basemap/indonesia.pmtiles` | Seluruh Indonesia | 0–8 | ±7 MB |
| `web/basemap/aoi.pmtiles` | 5 koridor gunung api (Merapi, Semeru, Sinabung, Kelud, Agung) | 0–14 | ±76 MB |

Buat ulang dengan CLI [`pmtiles`](https://github.com/protomaps/go-pmtiles/releases) (sekali saja, saat penyiapan):

```bash
pmtiles extract https://build.protomaps.com/<YYYYMMDD>.pmtiles web/basemap/aoi.pmtiles \
  --region=etl/basemap_region.geojson --maxzoom=14
pmtiles extract https://build.protomaps.com/<YYYYMMDD>.pmtiles web/basemap/indonesia.pmtiles \
  --bbox=94,-11.5,142,6.5 --maxzoom=8
```

Tersedia tema **Gelap** dan **Terang**. Bila arsip belum ada, peta tetap berjalan hanya dengan layer PostGIS `ST_AsMVT`.

---

## Integrasi MAGMA Indonesia

Klien `api/app/magma_client.py` mengikuti dokumentasi resmi *MAGMA Open API v2* (base URL `https://vsi.esdm.go.id/data`):
- Login `POST /api/login/stakeholder?app_id=…&secret_key=…`. Login dibatasi 1x per jam; token disimpan di `simpul.token_magma` dan dipakai ulang sampai `expired_at`.
- Data: `/api/v2/volcano/list`, `/api/v2/volcano/list/status`, `/api/v2/volcano/var`. Hanya endpoint di allowlist yang bisa dipanggil.
- Jarak antar panggilan ke MAGMA minimal 3 detik. Sinkronisasi berjalan tiap 5 menit, dengan cache di `simpul.cache_api`.
- Nama, status, dan rekomendasi ditampilkan persis seperti dari MAGMA, bersama waktu berlaku status dan penafian.

Isi `MAGMA_APP_ID` dan `MAGMA_SECRET_KEY` di `.env`. Jangan pernah meng-commit kredensial.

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
python -m unittest discover -s api/tests -p "test_constraints.py" -v
# Uji aturan MAGMA (butuh dependensi API, jalankan di kontainer)
docker compose exec api python -m unittest tests.test_magma -v
```

## Deploy ke VM (Ubuntu 24.04)

ETL tidak perlu diulang di server: data hasil ETL dipindahkan sebagai dump PostgreSQL. Dump juga membawa
token MAGMA yang masih berlaku, sehingga server tidak perlu login ulang.

**Penting:** laptop dan VM memakai kredensial MAGMA yang sama. Hentikan api di laptop (`docker compose stop api`)
sebelum VM berjalan, agar tidak ada dua penarik data MAGMA yang melanggar batas login 1x per jam.

1. **Di laptop — buat dump dan paket proyek** (dari folder induk `simpul/`):

   ```bash
   docker compose exec -T db pg_dump -U simpul -d simpul -Fc -Z 6 -n simpul > data/deploy/simpul.dump
   cd .. && tar --exclude=simpul/data/raw --exclude=simpul/data/work --exclude=simpul/REFERNSI-DESIGN \
       --exclude=simpul/api-magma.md --exclude=simpul/.git -czf simpul.tgz simpul
   scp simpul.tgz <user>@<ip-vm>:~
   ```

   Paket sudah berisi `.env`, `web/basemap/*.pmtiles`, dan `data/deploy/simpul.dump` (ketiganya tidak ada di git).

2. **Di VM — pasang Docker dan jalankan:**

   ```bash
   sudo apt update && sudo apt install -y docker.io docker-compose-v2
   sudo usermod -aG docker $USER && newgrp docker
   tar -xzf simpul.tgz && cd simpul
   nano .env        # ganti POSTGRES_PASSWORD dan ADMIN_TOKEN dengan nilai acak yang kuat
   docker compose up -d --build
   ```

3. **Pulihkan data lalu muat ulang graf:**

   ```bash
   docker compose exec -T db pg_restore -U simpul -d simpul --clean --if-exists --no-owner < data/deploy/simpul.dump
   docker compose exec -T db psql -U simpul -d simpul -c "VACUUM ANALYZE;"
   docker compose restart api      # graf jalan dimuat ulang (~1 menit)
   curl -s localhost:8080/api/health
   ```

4. **Buka akses:** `sudo ufw allow 8080/tcp` lalu buka `http://<ip-vm>:8080`. Untuk akses publik, pasang
   reverse proxy HTTPS (mis. Caddy) di depan port 8080.

Kebutuhan server: RAM ≥ 4 GB (api ~1,2 GB untuk graf, db ~0,7 GB), disk ≥ 5 GB. Bila ETL ingin dijalankan di
server, siapkan RAM ≥ 6 GB dan ikuti bagian *Menjalankan Pipeline ETL*.
