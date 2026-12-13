-- =============================================================================
-- SIMPUL — Skema Basis Data PostgreSQL 16 + PostGIS 3.4
-- Skema: simpul | SRID: EPSG:4326 | panjang dihitung dengan ST_Length(geom::geography)
--
-- 8 tabel statis diisi ETL (aoi, desa, titik_populasi, fasilitas, node_jalan,
-- ruas_jalan, meta_dataset, desa_akses) dan tabel dinamis diisi backend
-- (zona_bahaya, gunung_api_status, cache_api, token_magma, ruas_dampak).
-- Tidak ada data demo: jalankan ETL (`docker compose --profile etl run --rm etl`).
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS postgis;

CREATE SCHEMA IF NOT EXISTS simpul;

-- -----------------------------------------------------------------------------
-- Area kajian (AOI): satu baris per koridor gunung api
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.aoi (
    kode          TEXT PRIMARY KEY,                 -- sama dengan kode gunung MAGMA (ga_code)
    nama          TEXT NOT NULL,
    kode_gunung   TEXT NOT NULL,
    kabupaten     TEXT[] NOT NULL DEFAULT '{}',
    geom          GEOMETRY(MultiPolygon, 4326) NOT NULL,
    dibuat_pada   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- -----------------------------------------------------------------------------
-- Desa / kelurahan
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.desa (
    kode_desa        TEXT PRIMARY KEY,
    nama             TEXT NOT NULL,
    kecamatan        TEXT,
    kabupaten        TEXT,
    provinsi         TEXT,
    kode_aoi         TEXT REFERENCES simpul.aoi(kode) ON DELETE CASCADE,
    penduduk         INTEGER NOT NULL DEFAULT 0 CHECK (penduduk >= 0),
    tahun_penduduk   SMALLINT,
    sumber_penduduk  TEXT,
    geom             GEOMETRY(MultiPolygon, 4326) NOT NULL,
    titik_pusat      GEOMETRY(Point, 4326) NOT NULL
);

-- -----------------------------------------------------------------------------
-- Graf jalan
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.node_jalan (
    node_id    BIGINT PRIMARY KEY,
    komponen   INTEGER,                              -- ID komponen 2-edge-connected
    geom       GEOMETRY(Point, 4326) NOT NULL
);

CREATE TABLE IF NOT EXISTS simpul.ruas_jalan (
    ruas_id          BIGINT PRIMARY KEY,
    u                BIGINT NOT NULL REFERENCES simpul.node_jalan(node_id) ON DELETE CASCADE,
    v                BIGINT NOT NULL REFERENCES simpul.node_jalan(node_id) ON DELETE CASCADE,
    osm_way_ids      BIGINT[] NOT NULL DEFAULT '{}',
    nama             TEXT,
    highway          TEXT NOT NULL,
    is_jembatan      BOOLEAN NOT NULL DEFAULT FALSE,
    panjang_m        REAL NOT NULL CHECK (panjang_m >= 0),
    kecepatan_kmh    REAL NOT NULL CHECK (kecepatan_kmh > 0),
    waktu_tempuh_s   REAL NOT NULL CHECK (waktu_tempuh_s >= 0),
    is_graph_bridge  BOOLEAN NOT NULL DEFAULT FALSE,
    geom             GEOMETRY(LineString, 4326) NOT NULL
);

-- -----------------------------------------------------------------------------
-- Titik permukiman berbobot penduduk (di-snap ke node jalan)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.titik_populasi (
    id                 BIGSERIAL PRIMARY KEY,
    kode_desa          TEXT NOT NULL REFERENCES simpul.desa(kode_desa) ON DELETE CASCADE,
    bobot              REAL NOT NULL,
    populasi           REAL NOT NULL,
    sumber             TEXT NOT NULL CHECK (sumber IN ('worldpop', 'osm_building', 'titik_pusat')),
    node_id            BIGINT REFERENCES simpul.node_jalan(node_id) ON DELETE SET NULL,
    jarak_snap_m       REAL,
    tanpa_akses_jalan  BOOLEAN NOT NULL DEFAULT FALSE,
    geom               GEOMETRY(Point, 4326) NOT NULL
);

-- -----------------------------------------------------------------------------
-- Fasilitas penting dari OSM
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.fasilitas (
    id            BIGSERIAL PRIMARY KEY,
    osm_id        BIGINT,
    osm_tipe      TEXT,
    jenis         TEXT NOT NULL CHECK (jenis IN (
                      'rumah_sakit', 'puskesmas', 'klinik', 'sekolah',
                      'titik_kumpul', 'shelter', 'kantor_pemerintah')),
    nama          TEXT,
    bobot_kritis  SMALLINT NOT NULL DEFAULT 1,
    node_id       BIGINT REFERENCES simpul.node_jalan(node_id) ON DELETE SET NULL,
    jarak_snap_m  REAL,
    geom          GEOMETRY(Point, 4326) NOT NULL
);

-- -----------------------------------------------------------------------------
-- Akses dasar desa ke tiap jenis fasilitas (Langkah 3, diisi job analisis)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.desa_akses (
    kode_desa            TEXT NOT NULL REFERENCES simpul.desa(kode_desa) ON DELETE CASCADE,
    jenis                TEXT NOT NULL,
    waktu_rata2_s        REAL,
    porsi_dalam_ambang   REAL,
    ambang_s             REAL,
    penduduk_tanpa_jalur REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (kode_desa, jenis)
);

-- -----------------------------------------------------------------------------
-- Zona bahaya (radius rekomendasi MAGMA, KRB, gerakan tanah)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.zona_bahaya (
    id             BIGSERIAL PRIMARY KEY,
    jenis          TEXT NOT NULL CHECK (jenis IN ('krb_gunungapi', 'radius_rekomendasi', 'gerakan_tanah')),
    kode_gunung    TEXT,
    tingkat        SMALLINT,
    label          TEXT,
    sumber         TEXT,
    berlaku_sejak  TIMESTAMPTZ,
    diambil_pada   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    geom           GEOMETRY(MultiPolygon, 4326) NOT NULL
);

-- -----------------------------------------------------------------------------
-- Status gunung api MAGMA, disimpan apa adanya + riwayat
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.gunung_api_status (
    id                     BIGSERIAL PRIMARY KEY,
    kode_gunung            TEXT NOT NULL,
    nama                   TEXT NOT NULL,
    status_mentah          TEXT NOT NULL,          -- string status persis dari MAGMA
    level_angka            SMALLINT,               -- hanya untuk skor internal, tidak dikirim ke UI
    rekomendasi            TEXT,
    kabupaten              TEXT,
    provinsi               TEXT,
    elevasi_m              REAL,
    waktu_pembaruan_magma  TIMESTAMPTZ NOT NULL,   -- waktu laporan aktivitas (VAR) terakhir
    berlaku_sejak          TIMESTAMPTZ,            -- tanggal level aktivitas ditetapkan (since)
    diambil_pada           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    payload                JSONB,
    geom                   GEOMETRY(Point, 4326),
    UNIQUE (kode_gunung, waktu_pembaruan_magma)
);

CREATE OR REPLACE VIEW simpul.v_status_terkini AS
SELECT DISTINCT ON (kode_gunung) *
FROM simpul.gunung_api_status
ORDER BY kode_gunung, waktu_pembaruan_magma DESC, diambil_pada DESC;

-- -----------------------------------------------------------------------------
-- Cache respons API eksternal (pengganti Redis)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.cache_api (
    cache_key     TEXT PRIMARY KEY,                  -- sha256(endpoint + params terurut)
    endpoint      TEXT NOT NULL,                     -- nama di allowlist, bukan URL bebas
    params        JSONB NOT NULL DEFAULT '{}',
    status_http   SMALLINT,
    body          JSONB,
    diambil_pada  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    segar_sampai  TIMESTAMPTZ NOT NULL,
    basi_maks     TIMESTAMPTZ NOT NULL
);

-- -----------------------------------------------------------------------------
-- Token sesi MAGMA (satu baris, tidak pernah dikirim ke klien)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.token_magma (
    id                     SMALLINT PRIMARY KEY CHECK (id = 1),
    token                  TEXT,
    login_pada             TIMESTAMPTZ,            -- login sukses terakhir
    percobaan_login_pada   TIMESTAMPTZ,            -- percobaan terakhir (aturan 1x per jam)
    kedaluwarsa_pada       TIMESTAMPTZ
);

-- -----------------------------------------------------------------------------
-- Hasil pra-hitung dampak & komponen skor per ruas (Langkah 5–6)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.ruas_dampak (
    ruas_id                BIGINT PRIMARY KEY REFERENCES simpul.ruas_jalan(ruas_id) ON DELETE CASCADE,
    populasi_terisolasi    REAL NOT NULL DEFAULT 0,          -- P
    populasi_tanpa_faskes  JSONB NOT NULL DEFAULT '{}',      -- {"puskesmas": 4210, ...}
    fasilitas_terputus     JSONB NOT NULL DEFAULT '{}',      -- bobot_kritis per jenis, mis. {"rumah_sakit": 3}
    jumlah_fasilitas_terputus INTEGER NOT NULL DEFAULT 0,
    desa_terdampak         JSONB,                            -- [{kode_desa, populasi, porsi}]
    tambahan_waktu_s       REAL,                             -- rata-rata, ruas bukan graph bridge
    tambahan_orang_jam     REAL NOT NULL DEFAULT 0,          -- D
    paparan_bahaya         REAL NOT NULL DEFAULT 0,          -- H (0–1)
    zona                   TEXT[] NOT NULL DEFAULT '{}',
    skor                   REAL NOT NULL DEFAULT 0,
    peringkat              INTEGER,
    versi_graf             TEXT,
    dihitung_pada          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- -----------------------------------------------------------------------------
-- Atribusi dataset
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.meta_dataset (
    nama          TEXT PRIMARY KEY,
    url_sumber    TEXT,
    lisensi       TEXT,
    versi         TEXT,
    diunduh_pada  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    catatan       TEXT
);

-- -----------------------------------------------------------------------------
-- Index
-- -----------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_aoi_geom ON simpul.aoi USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_desa_geom ON simpul.desa USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_desa_aoi ON simpul.desa (kode_aoi);
CREATE INDEX IF NOT EXISTS idx_titik_populasi_geom ON simpul.titik_populasi USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_titik_populasi_node ON simpul.titik_populasi (node_id);
CREATE INDEX IF NOT EXISTS idx_titik_populasi_desa ON simpul.titik_populasi (kode_desa);
CREATE INDEX IF NOT EXISTS idx_fasilitas_geom ON simpul.fasilitas USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_fasilitas_jenis ON simpul.fasilitas (jenis);
CREATE INDEX IF NOT EXISTS idx_node_jalan_geom ON simpul.node_jalan USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_ruas_jalan_geom ON simpul.ruas_jalan USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_ruas_jalan_u ON simpul.ruas_jalan (u);
CREATE INDEX IF NOT EXISTS idx_ruas_jalan_v ON simpul.ruas_jalan (v);
CREATE INDEX IF NOT EXISTS idx_zona_bahaya_geom ON simpul.zona_bahaya USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_gunung_api_status_kode ON simpul.gunung_api_status (kode_gunung, waktu_pembaruan_magma DESC);
CREATE INDEX IF NOT EXISTS idx_ruas_dampak_peringkat ON simpul.ruas_dampak (peringkat);
CREATE INDEX IF NOT EXISTS idx_cache_api_basi ON simpul.cache_api (basi_maks);

-- -----------------------------------------------------------------------------
-- Generator Vector Tile (ST_AsMVT) untuk layer ruas, desa, zona, fasilitas, gunung
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION simpul.generate_mvt(p_layer TEXT, p_z INTEGER, p_x INTEGER, p_y INTEGER)
RETURNS BYTEA
LANGUAGE plpgsql
STABLE
PARALLEL SAFE
AS $$
DECLARE
    env3857 GEOMETRY := ST_TileEnvelope(p_z, p_x, p_y);
    env4326 GEOMETRY := ST_Transform(ST_TileEnvelope(p_z, p_x, p_y, margin => 0.03125), 4326);
    -- Toleransi penyederhanaan = setengah piksel tile (4096 unit per tile), dalam meter EPSG:3857
    tol DOUBLE PRECISION := 40075016.68 / (2 ^ p_z) / 4096 / 2;
    hasil BYTEA;
BEGIN
    IF p_layer = 'ruas' THEN
        SELECT ST_AsMVT(t, 'ruas', 4096, 'geom', 'ruas_id') INTO hasil FROM (
            SELECT r.ruas_id, r.nama, r.highway, r.is_jembatan, r.is_graph_bridge,
                   COALESCE(d.skor, 0)::real AS skor, d.peringkat,
                   COALESCE(d.populasi_terisolasi, 0)::real AS populasi_terisolasi,
                   ST_AsMVTGeom(ST_Simplify(ST_Transform(r.geom, 3857), tol), env3857, 4096, 64, TRUE) AS geom
            FROM simpul.ruas_jalan r
            LEFT JOIN simpul.ruas_dampak d USING (ruas_id)
            WHERE r.geom && env4326
              AND (p_z >= 13
                   OR r.highway IN ('motorway','trunk','primary','secondary','motorway_link','trunk_link','primary_link','secondary_link')
                   OR (p_z >= 11 AND r.highway IN ('tertiary','tertiary_link','unclassified'))
                   OR COALESCE(d.peringkat, 1000000) <= 300)
        ) t;
    ELSIF p_layer = 'desa' THEN
        SELECT ST_AsMVT(t, 'desa', 4096, 'geom', 'id') INTO hasil FROM (
            SELECT row_number() OVER () AS id, d.kode_desa, d.nama, d.kecamatan, d.kabupaten, d.penduduk,
                   ST_AsMVTGeom(ST_SimplifyPreserveTopology(ST_Transform(d.geom, 3857), tol * 4), env3857, 4096, 64, TRUE) AS geom
            FROM simpul.desa d
            WHERE d.geom && env4326
        ) t;
    ELSIF p_layer = 'zona' THEN
        SELECT ST_AsMVT(t, 'zona', 4096, 'geom', 'id') INTO hasil FROM (
            SELECT z.id, z.jenis, z.kode_gunung, z.tingkat, z.label,
                   ST_AsMVTGeom(ST_Transform(z.geom, 3857), env3857, 4096, 64, TRUE) AS geom
            FROM simpul.zona_bahaya z
            WHERE z.geom && env4326
        ) t;
    ELSIF p_layer = 'fasilitas' THEN
        SELECT ST_AsMVT(t, 'fasilitas', 4096, 'geom', 'id') INTO hasil FROM (
            SELECT f.id, f.jenis, f.nama, f.bobot_kritis,
                   ST_AsMVTGeom(ST_Transform(f.geom, 3857), env3857, 4096, 64, TRUE) AS geom
            FROM simpul.fasilitas f
            WHERE f.geom && env4326
              AND (p_z >= 12 OR f.jenis IN ('rumah_sakit', 'puskesmas'))
        ) t;
    ELSIF p_layer = 'gunung' THEN
        SELECT ST_AsMVT(t, 'gunung', 4096, 'geom') INTO hasil FROM (
            SELECT s.kode_gunung, s.nama, s.status_mentah,
                   ST_AsMVTGeom(ST_Transform(s.geom, 3857), env3857, 4096, 64, TRUE) AS geom
            FROM simpul.v_status_terkini s
            WHERE s.geom IS NOT NULL AND s.geom && env4326
        ) t;
    ELSE
        RAISE EXCEPTION 'layer tidak dikenal: %', p_layer;
    END IF;
    RETURN hasil;
END;
$$;
