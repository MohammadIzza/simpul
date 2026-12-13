# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

SIMPUL: Web GIS for road-network disconnection analysis (village isolation, critical-road priority) integrated with MAGMA Indonesia volcano status. Areas of interest (AOI): Merapi (MER) and Semeru (SMR), defined in [etl/aoi.json](etl/aoi.json). Code, comments, identifiers and docs are in Bahasa Indonesia — keep that convention. Hard requirement: 100% open-source/free, no paid APIs, no Redis, no external tile server or CDN at runtime.

## Commands

```bash
cp .env.example .env                      # set POSTGRES_PASSWORD, ADMIN_TOKEN, MAGMA_APP_ID, MAGMA_SECRET_KEY
docker compose up -d --build              # db + api + web → http://localhost:8080 (Swagger: /api/docs)

# ETL (data in ./data/raw: java.osm.pbf, idn_admin_boundaries.gdb, worldpop_idn_2026.tif — see README)
docker compose --profile etl run --rm etl python 01_osm_graf.py      # road graph (~15 min)
docker compose --profile etl run --rm etl python 02_desa_populasi.py
docker compose --profile etl run --rm etl python 03_fasilitas.py
curl -X POST localhost:8080/api/admin/reload-graf -H "X-Admin-Token: <ADMIN_TOKEN>"
docker compose --profile etl run --rm etl python 04_dampak_skor.py   # calls /api/admin/hitung-ulang (~40 min), then VACUUM ANALYZE

# Tests
python -m unittest api.tests.test_constraints -v                      # host (needs networkx)
docker compose exec api python -m unittest tests.test_magma -v        # MAGMA rule tests (image copies tests at build)
```

## Architecture

- **db** (`postgis/postgis:16-3.4`, `shm_size: 512mb` — default 64 MB breaks parallel `ST_AsMVT`): schema `simpul`, SRID 4326, no demo data. [db/init/001_schema.sql](db/init/001_schema.sql) defines tables (`aoi`, `desa`, `node_jalan`, `ruas_jalan`, `titik_populasi`, `fasilitas`, `desa_akses`, `zona_bahaya`, `gunung_api_status`, `ruas_dampak`, …) and `simpul.generate_mvt(layer,z,x,y)` for layers `ruas|desa|zona|fasilitas|gunung`. Changing that function needs a manual `CREATE OR REPLACE` on an existing DB (init scripts only run on an empty volume). MAGMA token and API cache are Postgres tables (`token_magma`, `cache_api`) — replaces Redis.
- **api** (FastAPI, [main.py](api/app/main.py)): lifespan opens a psycopg pool, loads the road graph into memory (`GrafJalan` in [graf.py](api/app/graf.py), ~1.2 GB for ~576k ruas) and starts APScheduler ([scheduler.py](api/app/scheduler.py)). Process-local state → uvicorn **must run `--workers 1`**, api container has **no host port** (only via nginx).
  - [graf.py](api/app/graf.py): undirected graph, labeled multi-source Dijkstra, bridge simulation (BFS smaller side) and detour simulation; [analisis.py](api/app/analisis.py) runs the `hitung-ulang` job (writes `ruas_dampak`, `desa_akses`, radius zones) and caches priority results; [skor.py](api/app/skor.py) is the pure 5-component score. CPU-heavy work in request handlers must go through `asyncio.to_thread`.
  - Routers: `umum` (health, meta, layers, `/tiles/{layer}/{z}/{x}/{y}.pbf`), `gunung_api`, `spasial` (desa, fasilitas, ruas), `analisis` (`POST /api/simulasi`, `/api/prioritas[.csv]`, admin `/api/admin/*` with header `X-Admin-Token`). Responses use the `{data, meta}` envelope from [respon.py](api/app/respon.py).
  - [magma_client.py](api/app/magma_client.py) is the only module calling MAGMA (`https://vsi.esdm.go.id/data`). Competition rules enforced in code: endpoint allowlist `MAGMA_ENDPOINTS` (only the 3 endpoints actually used + login), ≥3 s between calls (global lock), login at most once per hour (attempt time persisted in `token_magma`, token reused until expiry), status/recommendation stored verbatim. `httpx`/`httpcore` loggers are set to WARNING because the login URL carries `secret_key`. Credentials only in `.env`; `api-magma.md` holds the real secret and is gitignored.
- **web** (nginx + vanilla MapLibre, [main.js](web/main.js), [styles.css](web/styles.css)): light monochrome UI, black = active element, 2 px gradient line only on top-level cards. Fully offline: libraries/fonts/sprites in `web/vendor/`, basemap = Protomaps PMTiles `web/basemap/{indonesia,aoi}.pmtiles` (gitignored). CSP `connect-src 'self'`; tests forbid external URLs. Each new file served from `web/` needs a volume mount in `docker-compose.yml`.
- **etl** (Debian slim, profile `etl`): [common.py](etl/common.py) holds paths and helpers. 01 cuts the Java PBF per AOI by bbox + filters vehicle highways (no `service`) with osmium before pyrosm — polygon extract of the full PBF runs out of memory in Docker. Needs ~5 GB RAM for Docker.

## Constraints enforced by tests

[test_constraints.py](api/tests/test_constraints.py): no `redis`; ETL image Debian with `osmium-tool` and `pyrosm==0.29.1`; api `--workers 1` without `ports`; ETL under profile; schema `simpul`/4326/MVT/PG cache tables; nginx Range + proxy; offline frontend (no external URLs or MAGMA credentials, CSP, vendor files); score and graph logic. [test_magma.py](api/tests/test_magma.py): allowlist, ≥3 s gap, no 429 retry, verbatim status, no credential logging.

Deploy: README section "Deploy ke VM" (dump/restore instead of rerunning ETL; stop the laptop api so only one machine uses the MAGMA credentials). Spec draft: `SIMPUL - Spesifikasi Analisis Data dan API.md` (adapted to real data, not followed literally).
