-- =============================================================================
-- SIMPUL — Skema Basis Data Spasial PostgreSQL 16 + PostGIS 3.4
-- Skema: simpul | SRID: EPSG:4326
-- Termasuk tabel cache & token MAGMA (pengganti Redis) serta fungsi ST_AsMVT
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE SCHEMA IF NOT EXISTS simpul;

-- -----------------------------------------------------------------------------
-- 1. Metadata Wilayah Kajian (Area of Interest / AOI)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.metadata_aoi (
    id              INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    nama            TEXT NOT NULL,
    deskripsi       TEXT,
    bbox            GEOMETRY(Polygon, 4326) NOT NULL,
    center_lon      DOUBLE PRECISION NOT NULL,
    center_lat      DOUBLE PRECISION NOT NULL,
    default_zoom    DOUBLE PRECISION NOT NULL DEFAULT 11.5,
    sumber_osm      TEXT DEFAULT 'OpenStreetMap (Geofabrik / OSMnx)',
    sumber_populasi TEXT DEFAULT 'WorldPop / BPS',
    diperbarui_pada TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- -----------------------------------------------------------------------------
-- 2. Simpul Jaringan Jalan (Nodes)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.simpul_jalan (
    node_id         BIGINT PRIMARY KEY,
    osm_id          BIGINT,
    derajat         INTEGER NOT NULL DEFAULT 0,
    elevasi_m       DOUBLE PRECISION,
    is_evakuasi     BOOLEAN NOT NULL DEFAULT FALSE,
    geom            GEOMETRY(Point, 4326) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_simpul_jalan_geom
    ON simpul.simpul_jalan USING GIST (geom);

-- -----------------------------------------------------------------------------
-- 3. Ruas Jaringan Jalan (Edges)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.ruas_jalan (
    ruas_id                BIGINT PRIMARY KEY,
    osm_id                 BIGINT,
    u_node                 BIGINT NOT NULL REFERENCES simpul.simpul_jalan(node_id) ON DELETE CASCADE,
    v_node                 BIGINT NOT NULL REFERENCES simpul.simpul_jalan(node_id) ON DELETE CASCADE,
    nama                   TEXT NOT NULL DEFAULT 'Jalan Tanpa Nama',
    kelas_jalan            TEXT NOT NULL DEFAULT 'unclassified',
    panjang_m              DOUBLE PRECISION NOT NULL CHECK (panjang_m >= 0),
    kecepatan_kmj          DOUBLE PRECISION NOT NULL DEFAULT 30.0 CHECK (kecepatan_kmj > 0),
    waktu_tempuh_detik     DOUBLE PRECISION NOT NULL CHECK (waktu_tempuh_detik >= 0),
    satu_arah              BOOLEAN NOT NULL DEFAULT FALSE,
    jembatan               BOOLEAN NOT NULL DEFAULT FALSE,
    permukaan              TEXT DEFAULT 'asphalt',
    -- Metrik analisis keterputusan graf & kerentanan (diisi oleh ETL 04 / skor.py)
    is_jembatan_kritis     BOOLEAN NOT NULL DEFAULT FALSE,
    betweenness_centrality DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    desa_terdampak         INTEGER NOT NULL DEFAULT 0,
    jiwa_terisolasi        INTEGER NOT NULL DEFAULT 0,
    fasilitas_terdampak    INTEGER NOT NULL DEFAULT 0,
    delta_jarak_rata_m     DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    jarak_gunung_m         DOUBLE PRECISION,
    kode_gunung_terdekat   TEXT,
    skor_kerentanan        DOUBLE PRECISION NOT NULL DEFAULT 0.0 CHECK (skor_kerentanan BETWEEN 0 AND 100),
    kelas_kerentanan       TEXT NOT NULL DEFAULT 'rendah' CHECK (kelas_kerentanan IN ('rendah', 'sedang', 'tinggi', 'kritis')),
    geom                   GEOMETRY(LineString, 4326) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ruas_jalan_geom
    ON simpul.ruas_jalan USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_ruas_jalan_uv
    ON simpul.ruas_jalan (u_node, v_node);
CREATE INDEX IF NOT EXISTS idx_ruas_jalan_skor
    ON simpul.ruas_jalan (skor_kerentanan DESC);
CREATE INDEX IF NOT EXISTS idx_ruas_jalan_kelas
    ON simpul.ruas_jalan (kelas_kerentanan);

-- -----------------------------------------------------------------------------
-- 4. Wilayah Administrasi Desa / Kelurahan & Populasi
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.desa (
    desa_id                TEXT PRIMARY KEY,
    nama                   TEXT NOT NULL,
    kecamatan              TEXT,
    kabupaten              TEXT,
    provinsi               TEXT,
    populasi               INTEGER NOT NULL DEFAULT 0 CHECK (populasi >= 0),
    luas_km2               DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    kepadatan_jiwa_km2     DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    simpul_terdekat        BIGINT REFERENCES simpul.simpul_jalan(node_id) ON DELETE SET NULL,
    jarak_faskes_m         DOUBLE PRECISION,
    jarak_evakuasi_m       DOUBLE PRECISION,
    jarak_gunung_m         DOUBLE PRECISION,
    kode_gunung_terdekat   TEXT,
    indeks_keterisolasian  DOUBLE PRECISION NOT NULL DEFAULT 0.0 CHECK (indeks_keterisolasian BETWEEN 0 AND 100),
    skor_risiko            DOUBLE PRECISION NOT NULL DEFAULT 0.0 CHECK (skor_risiko BETWEEN 0 AND 100),
    geom                   GEOMETRY(MultiPolygon, 4326) NOT NULL,
    centroid               GEOMETRY(Point, 4326)
);

CREATE INDEX IF NOT EXISTS idx_desa_geom
    ON simpul.desa USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_desa_centroid
    ON simpul.desa USING GIST (centroid);
CREATE INDEX IF NOT EXISTS idx_desa_skor
    ON simpul.desa (skor_risiko DESC);

-- -----------------------------------------------------------------------------
-- 5. Fasilitas Kritis (Faskes, Evakuasi, Pendidikan, Posko, Logistik)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.fasilitas (
    fasilitas_id    BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    osm_id          BIGINT,
    nama            TEXT NOT NULL,
    kategori        TEXT NOT NULL CHECK (kategori IN ('faskes', 'evakuasi', 'pendidikan', 'posko', 'logistik')),
    subkategori     TEXT,
    kapasitas       INTEGER,
    desa_id         TEXT REFERENCES simpul.desa(desa_id) ON DELETE SET NULL,
    simpul_terdekat BIGINT REFERENCES simpul.simpul_jalan(node_id) ON DELETE SET NULL,
    geom            GEOMETRY(Point, 4326) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_fasilitas_geom
    ON simpul.fasilitas USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_fasilitas_kategori
    ON simpul.fasilitas (kategori);

-- -----------------------------------------------------------------------------
-- 6. Gunung Api Indonesia (Integrasi MAGMA Indonesia / PVMBG)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.gunung_api (
    kode_gunung      TEXT PRIMARY KEY,
    nama             TEXT NOT NULL,
    provinsi         TEXT,
    kabupaten        TEXT,
    elevasi_mdpl     INTEGER,
    level_aktivitas  INTEGER NOT NULL DEFAULT 1 CHECK (level_aktivitas BETWEEN 1 AND 4),
    status_aktivitas TEXT NOT NULL DEFAULT 'Level I (Normal)',
    radius_bahaya_km DOUBLE PRECISION NOT NULL DEFAULT 3.0 CHECK (radius_bahaya_km >= 0),
    rekomendasi      TEXT,
    laporan_terakhir TEXT,
    waktu_laporan    TIMESTAMPTZ,
    sumber           TEXT NOT NULL DEFAULT 'MAGMA Indonesia',
    payload_mentah   JSONB,
    geom             GEOMETRY(Point, 4326) NOT NULL,
    diperbarui_pada  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_gunung_api_geom
    ON simpul.gunung_api USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_gunung_api_level
    ON simpul.gunung_api (level_aktivitas DESC);

-- -----------------------------------------------------------------------------
-- 7. Token Autentikasi MAGMA API (Pengganti Redis)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.token_magma (
    provider        TEXT PRIMARY KEY DEFAULT 'magma',
    access_token    TEXT NOT NULL,
    token_type      TEXT NOT NULL DEFAULT 'Bearer',
    expires_at      TIMESTAMPTZ NOT NULL,
    diperbarui_pada TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- -----------------------------------------------------------------------------
-- 8. Cache Respons API berbasis PostgreSQL (Pengganti Redis)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.cache_api (
    cache_key       TEXT PRIMARY KEY,
    payload         JSONB NOT NULL,
    etag            TEXT,
    expires_at      TIMESTAMPTZ NOT NULL,
    diperbarui_pada TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_cache_api_expires
    ON simpul.cache_api (expires_at);

-- -----------------------------------------------------------------------------
-- 9. Log Skenario Simulasi Keterputusan Jalan
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simpul.log_simulasi (
    simulasi_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    nama_skenario TEXT,
    ruas_terputus BIGINT[] NOT NULL,
    ringkasan     JSONB NOT NULL,
    dibuat_pada   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- -----------------------------------------------------------------------------
-- 10. Fungsi Generator Mapbox Vector Tiles (ST_AsMVT)
--     Menghasilkan tile MVT langsung dari PostGIS untuk layer SIMPUL
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION simpul.generate_mvt(
    p_layer TEXT,
    p_z INTEGER,
    p_x INTEGER,
    p_y INTEGER
) RETURNS BYTEA
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
    v_bounds GEOMETRY := ST_TileEnvelope(p_z, p_x, p_y);
    v_bounds_4326 GEOMETRY := ST_Transform(v_bounds, 4326);
    v_mvt BYTEA;
BEGIN
    IF p_layer = 'ruas_jalan' THEN
        SELECT ST_AsMVT(q, 'ruas_jalan', 4096, 'geom') INTO v_mvt
        FROM (
            SELECT
                r.ruas_id,
                r.nama,
                r.kelas_jalan,
                ROUND(r.panjang_m::numeric, 1) AS panjang_m,
                r.jembatan,
                r.is_jembatan_kritis,
                r.desa_terdampak,
                r.jiwa_terisolasi,
                r.fasilitas_terdampak,
                ROUND(r.skor_kerentanan::numeric, 2) AS skor_kerentanan,
                r.kelas_kerentanan,
                r.kode_gunung_terdekat,
                ST_AsMVTGeom(ST_Transform(r.geom, 3857), v_bounds, 4096, 64, TRUE) AS geom
            FROM simpul.ruas_jalan r
            WHERE ST_Intersects(r.geom, v_bounds_4326)
        ) q
        WHERE q.geom IS NOT NULL;

    ELSIF p_layer = 'desa' THEN
        SELECT ST_AsMVT(q, 'desa', 4096, 'geom') INTO v_mvt
        FROM (
            SELECT
                d.desa_id,
                d.nama,
                d.kecamatan,
                d.kabupaten,
                d.populasi,
                ROUND(d.luas_km2::numeric, 2) AS luas_km2,
                ROUND(d.indeks_keterisolasian::numeric, 2) AS indeks_keterisolasian,
                ROUND(d.skor_risiko::numeric, 2) AS skor_risiko,
                ROUND(COALESCE(d.jarak_gunung_m, 0)::numeric, 0) AS jarak_gunung_m,
                ST_AsMVTGeom(ST_Transform(d.geom, 3857), v_bounds, 4096, 64, TRUE) AS geom
            FROM simpul.desa d
            WHERE ST_Intersects(d.geom, v_bounds_4326)
        ) q
        WHERE q.geom IS NOT NULL;

    ELSIF p_layer = 'fasilitas' THEN
        SELECT ST_AsMVT(q, 'fasilitas', 4096, 'geom') INTO v_mvt
        FROM (
            SELECT
                f.fasilitas_id,
                f.nama,
                f.kategori,
                f.subkategori,
                COALESCE(f.kapasitas, 0) AS kapasitas,
                f.desa_id,
                ST_AsMVTGeom(ST_Transform(f.geom, 3857), v_bounds, 4096, 64, TRUE) AS geom
            FROM simpul.fasilitas f
            WHERE ST_Intersects(f.geom, v_bounds_4326)
        ) q
        WHERE q.geom IS NOT NULL;

    ELSIF p_layer = 'gunung_api' THEN
        SELECT ST_AsMVT(q, 'gunung_api', 4096, 'geom') INTO v_mvt
        FROM (
            SELECT
                g.kode_gunung,
                g.nama,
                g.provinsi,
                g.elevasi_mdpl,
                g.level_aktivitas,
                g.status_aktivitas,
                g.radius_bahaya_km,
                ST_AsMVTGeom(ST_Transform(g.geom, 3857), v_bounds, 4096, 64, TRUE) AS geom
            FROM simpul.gunung_api g
            WHERE ST_Intersects(g.geom, v_bounds_4326)
        ) q
        WHERE q.geom IS NOT NULL;

    ELSIF p_layer = 'zona_bahaya' THEN
        SELECT ST_AsMVT(q, 'zona_bahaya', 4096, 'geom') INTO v_mvt
        FROM (
            SELECT
                g.kode_gunung,
                g.nama,
                g.level_aktivitas,
                g.status_aktivitas,
                g.radius_bahaya_km,
                ST_AsMVTGeom(
                    ST_Transform(
                        ST_Buffer(g.geom::geography, GREATEST(g.radius_bahaya_km, 1.0) * 1000.0)::geometry,
                        3857
                    ),
                    v_bounds, 4096, 64, TRUE
                ) AS geom
            FROM simpul.gunung_api g
            WHERE ST_Intersects(
                ST_Buffer(g.geom::geography, GREATEST(g.radius_bahaya_km, 1.0) * 1000.0)::geometry,
                v_bounds_4326
            )
        ) q
        WHERE q.geom IS NOT NULL;
    ELSE
        RETURN NULL;
    END IF;

    RETURN COALESCE(v_mvt, ''::bytea);
END;
$$;

-- =============================================================================
-- DATA AWAL (SEED DEMO KAWASAN MERAPI - SLEMAN)
-- Memastikan aplikasi langsung dapat dieksplorasi sebelum ETL offline dijalankan.
-- Pipeline ETL offline (01..04) akan mengganti data ini dengan dataset penuh.
-- =============================================================================

INSERT INTO simpul.metadata_aoi (id, nama, deskripsi, bbox, center_lon, center_lat, default_zoom, sumber_osm, sumber_populasi)
VALUES (
    1,
    'Kawasan Lereng Selatan Gunung Merapi - Kabupaten Sleman',
    'Koridor evakuasi dan jaringan jalan lereng selatan Merapi (Cangkringan, Pakem, Turi, Ngemplak). Data awal bawaan sebelum pemuatan OSM/WorldPop penuh.',
    ST_MakeEnvelope(110.34, -7.75, 110.52, -7.52, 4326),
    110.435,
    -7.635,
    11.5,
    'Data Awal SIMPUL (Jalankan profil ETL untuk OSM penuh)',
    'Estimasi BPS Sleman (Jalankan profil ETL untuk WorldPop)'
)
ON CONFLICT (id) DO NOTHING;

-- Gunung Api referensi (termasuk Merapi dan beberapa gunung aktif utama Indonesia)
INSERT INTO simpul.gunung_api (
    kode_gunung, nama, provinsi, kabupaten, elevasi_mdpl,
    level_aktivitas, status_aktivitas, radius_bahaya_km,
    rekomendasi, laporan_terakhir, waktu_laporan, sumber, geom
) VALUES
(
    'MER', 'Gunung Merapi', 'DI Yogyakarta / Jawa Tengah', 'Sleman, Magelang, Boyolali, Klaten', 2968,
    3, 'Level III (Siaga)', 7.0,
    'Potensi bahaya saat ini berupa guguran lava dan awanpanas pada sektor selatan-barat daya (Sungai Boyong, Bedog, Krasak, Bebeng) maksimal 7 km dan tenggara (Sungai Woro, Gendol) maksimal 5 km.',
    'Aktivitas guguran lava pijar teramati ke arah barat daya dengan jarak luncur 1.500 meter; gempa guguran dan hybrid masih tinggi.',
    NOW() - INTERVAL '2 hours', 'MAGMA Indonesia (Seed Awal)',
    ST_SetSRID(ST_MakePoint(110.4457, -7.5407), 4326)
),
(
    'SEM', 'Gunung Semeru', 'Jawa Timur', 'Lumajang, Malang', 3676,
    2, 'Level II (Waspada)', 5.0,
    'Tidak melakukan aktivitas apapun di sektor tenggara di sepanjang Besuk Kobokan sejauh 8 km dari puncak.',
    'Teramati letusan abu vulkanik setinggi 600 m di atas puncak condong ke utara.',
    NOW() - INTERVAL '3 hours', 'MAGMA Indonesia (Seed Awal)',
    ST_SetSRID(ST_MakePoint(112.9224, -8.1077), 4326)
),
(
    'KEL', 'Gunung Kelud', 'Jawa Timur', 'Kediri, Blitar, Malang', 1731,
    1, 'Level I (Normal)', 2.0,
    'Masyarakat dan wisatawan diimbau tidak mendekati kawah aktif dalam radius 2 km.',
    'Visual gunung jelas, asap kawah tidak teramati, kegempaan dalam batas normal.',
    NOW() - INTERVAL '4 hours', 'MAGMA Indonesia (Seed Awal)',
    ST_SetSRID(ST_MakePoint(112.3080, -7.9300), 4326)
),
(
    'SIN', 'Gunung Sinabung', 'Sumatera Utara', 'Karo', 2460,
    2, 'Level II (Waspada)', 4.5,
    'Masyarakat tidak melakukan aktivitas di desa-desa yang sudah direlokasi serta lokasi dalam radius 3 km dari puncak.',
    'Asap putih tipis setinggi 100 m dari puncak, kegempaan vulkanik dangkal rendah.',
    NOW() - INTERVAL '5 hours', 'MAGMA Indonesia (Seed Awal)',
    ST_SetSRID(ST_MakePoint(98.3920, 3.1700), 4326)
)
ON CONFLICT (kode_gunung) DO NOTHING;

-- Simpul jaringan jalan (Nodes)
INSERT INTO simpul.simpul_jalan (node_id, osm_id, derajat, elevasi_m, is_evakuasi, geom) VALUES
(101, 1000101, 2, 1050, FALSE, ST_SetSRID(ST_MakePoint(110.4220, -7.5880), 4326)), -- Kaliurang Atas
(102, 1000102, 3,  890, FALSE, ST_SetSRID(ST_MakePoint(110.4240, -7.6060), 4326)), -- Hargobinangun
(103, 1000103, 1,  940, FALSE, ST_SetSRID(ST_MakePoint(110.4520, -7.5850), 4326)), -- Kinahrejo / Umbulharjo Utara
(104, 1000104, 3,  780, FALSE, ST_SetSRID(ST_MakePoint(110.4510, -7.6080), 4326)), -- Umbulharjo
(105, 1000105, 1,  860, FALSE, ST_SetSRID(ST_MakePoint(110.4740, -7.5960), 4326)), -- Kalitengah / Glagaharjo Utara
(106, 1000106, 3,  710, FALSE, ST_SetSRID(ST_MakePoint(110.4710, -7.6180), 4326)), -- Glagaharjo
(107, 1000107, 3,  650, FALSE, ST_SetSRID(ST_MakePoint(110.4590, -7.6300), 4326)), -- Kepuharjo / Jembatan Kali Gendol
(108, 1000108, 4,  540, TRUE,  ST_SetSRID(ST_MakePoint(110.4250, -7.6380), 4326)), -- Simpang Pakem (Koridor Evakuasi)
(109, 1000109, 3,  520, FALSE, ST_SetSRID(ST_MakePoint(110.3980, -7.6340), 4326)), -- Turi / Girikerto
(110, 1000110, 1,  790, FALSE, ST_SetSRID(ST_MakePoint(110.3950, -7.6050), 4326)), -- Girikerto Utara
(111, 1000111, 4,  430, TRUE,  ST_SetSRID(ST_MakePoint(110.4560, -7.6620), 4326)), -- Cangkringan / Wukirsari
(112, 1000112, 3,  410, FALSE, ST_SetSRID(ST_MakePoint(110.4780, -7.6560), 4326)), -- Argomulyo Timur
(113, 1000113, 3,  340, TRUE,  ST_SetSRID(ST_MakePoint(110.4180, -7.6740), 4326)), -- Koridor Jalan Kaliurang KM 14
(114, 1000114, 3,  310, TRUE,  ST_SetSRID(ST_MakePoint(110.3880, -7.6780), 4326)), -- Sleman Kota / RSUD
(115, 1000115, 3,  295, TRUE,  ST_SetSRID(ST_MakePoint(110.4540, -7.6940), 4326))  -- Ngemplak Selatan
ON CONFLICT (node_id) DO NOTHING;

-- Ruas jaringan jalan (Edges) dengan beberapa jembatan kritis (articulation bridges)
INSERT INTO simpul.ruas_jalan (
    ruas_id, osm_id, u_node, v_node, nama, kelas_jalan,
    panjang_m, kecepatan_kmj, waktu_tempuh_detik, satu_arah, jembatan, permukaan,
    is_jembatan_kritis, betweenness_centrality, desa_terdampak, jiwa_terisolasi,
    fasilitas_terdampak, delta_jarak_rata_m, jarak_gunung_m, kode_gunung_terdekat,
    skor_kerentanan, kelas_kerentanan, geom
) VALUES
(201, 2000201, 101, 102, 'Jl. Kaliurang Utara (Hargobinangun)', 'secondary', 2020, 35, 208, FALSE, FALSE, 'asphalt',
 TRUE,  0.14, 1, 2100, 0, 0, 5800, 'MER', 62.5, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4220, -7.5880), ST_MakePoint(110.4240, -7.6060)), 4326)),

(202, 2000202, 102, 108, 'Jl. Kaliurang - Pakem (Jembatan Boyong)', 'primary', 3560, 45, 285, FALSE, TRUE, 'asphalt',
 FALSE, 0.31, 2, 0, 1, 4200, 8100, 'MER', 58.4, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4240, -7.6060), ST_MakePoint(110.4250, -7.6380)), 4326)),

(203, 2000203, 103, 104, 'Jl. Evakuasi Kinahrejo - Umbulharjo', 'tertiary', 2560, 30, 307, FALSE, TRUE, 'asphalt',
 TRUE,  0.16, 1, 4850, 1, 0, 5200, 'MER', 86.2, 'kritis',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4520, -7.5850), ST_MakePoint(110.4510, -7.6080)), 4326)),

(204, 2000204, 102, 104, 'Jl. Penghubung Hargobinangun - Umbulharjo', 'tertiary', 2980, 35, 306, FALSE, FALSE, 'asphalt',
 FALSE, 0.22, 2, 0, 0, 3100, 7200, 'MER', 47.8, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4240, -7.6060), ST_MakePoint(110.4510, -7.6080)), 4326)),

(205, 2000205, 105, 106, 'Jl. Evakuasi Kalitengah - Glagaharjo', 'tertiary', 2480, 30, 298, FALSE, TRUE, 'concrete',
 TRUE,  0.18, 1, 3920, 1, 0, 6100, 'MER', 82.4, 'kritis',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4740, -7.5960), ST_MakePoint(110.4710, -7.6180)), 4326)),

(206, 2000206, 104, 107, 'Jl. Cangkringan Utara (Jembatan Kali Kuning)', 'secondary', 2600, 40, 234, FALSE, TRUE, 'asphalt',
 FALSE, 0.28, 2, 0, 1, 3850, 8900, 'MER', 64.0, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4510, -7.6080), ST_MakePoint(110.4590, -7.6300)), 4326)),

(207, 2000207, 106, 107, 'Jembatan Kali Gendol (Glagaharjo - Kepuharjo)', 'secondary', 1880, 35, 193, FALSE, TRUE, 'asphalt',
 FALSE, 0.26, 2, 0, 1, 4600, 9200, 'MER', 76.5, 'kritis',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4710, -7.6180), ST_MakePoint(110.4590, -7.6300)), 4326)),

(208, 2000208, 106, 112, 'Jl. Glagaharjo - Argomulyo Timur', 'tertiary', 4280, 35, 440, FALSE, FALSE, 'asphalt',
 FALSE, 0.15, 1, 0, 0, 2900, 11200, 'MER', 41.2, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4710, -7.6180), ST_MakePoint(110.4780, -7.6560)), 4326)),

(209, 2000209, 107, 111, 'Jl. Raya Cangkringan - Wukirsari', 'primary', 3580, 45, 286, FALSE, FALSE, 'asphalt',
 FALSE, 0.36, 3, 0, 2, 3400, 11800, 'MER', 67.3, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4590, -7.6300), ST_MakePoint(110.4560, -7.6620)), 4326)),

(210, 2000210, 108, 111, 'Jl. Pakem - Cangkringan', 'secondary', 4350, 45, 348, FALSE, FALSE, 'asphalt',
 FALSE, 0.25, 2, 0, 1, 2100, 12100, 'MER', 45.6, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4250, -7.6380), ST_MakePoint(110.4560, -7.6620)), 4326)),

(211, 2000211, 109, 110, 'Jl. Evakuasi Girikerto Utara (Turi)', 'tertiary', 3240, 30, 389, FALSE, TRUE, 'asphalt',
 TRUE,  0.14, 1, 5600, 1, 0, 7400, 'MER', 79.8, 'kritis',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.3980, -7.6340), ST_MakePoint(110.3950, -7.6050)), 4326)),

(212, 2000212, 108, 109, 'Jl. Pakem - Turi', 'secondary', 3010, 45, 241, FALSE, FALSE, 'asphalt',
 FALSE, 0.24, 1, 0, 1, 2600, 11400, 'MER', 49.0, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4250, -7.6380), ST_MakePoint(110.3980, -7.6340)), 4326)),

(213, 2000213, 108, 113, 'Jl. Kaliurang KM 14 - Pakem', 'trunk', 4080, 55, 267, FALSE, FALSE, 'asphalt',
 FALSE, 0.42, 3, 0, 2, 2450, 13200, 'MER', 54.1, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4250, -7.6380), ST_MakePoint(110.4180, -7.6740)), 4326)),

(214, 2000214, 109, 114, 'Jl. Turi - Sleman Kota', 'secondary', 5020, 45, 402, FALSE, FALSE, 'asphalt',
 FALSE, 0.19, 1, 0, 1, 1950, 14900, 'MER', 32.5, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.3980, -7.6340), ST_MakePoint(110.3880, -7.6780)), 4326)),

(215, 2000215, 113, 114, 'Jl. Palagan - Sleman Kota', 'primary', 3350, 50, 241, FALSE, FALSE, 'asphalt',
 FALSE, 0.27, 1, 0, 1, 1500, 15600, 'MER', 28.4, 'rendah',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4180, -7.6740), ST_MakePoint(110.3880, -7.6780)), 4326)),

(216, 2000216, 111, 112, 'Jl. Wukirsari - Argomulyo', 'tertiary', 2520, 35, 259, FALSE, FALSE, 'asphalt',
 FALSE, 0.13, 1, 0, 0, 1400, 13400, 'MER', 24.8, 'rendah',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4560, -7.6620), ST_MakePoint(110.4780, -7.6560)), 4326)),

(217, 2000217, 111, 115, 'Jl. Cangkringan - Ngemplak', 'primary', 3560, 50, 256, FALSE, FALSE, 'asphalt',
 FALSE, 0.30, 2, 0, 1, 1800, 15200, 'MER', 35.2, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4560, -7.6620), ST_MakePoint(110.4540, -7.6940)), 4326)),

(218, 2000218, 113, 115, 'Jl. Besi - Jangkang (Ngemplak)', 'secondary', 4540, 45, 363, FALSE, FALSE, 'asphalt',
 FALSE, 0.21, 1, 0, 0, 1200, 16100, 'MER', 22.0, 'rendah',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4180, -7.6740), ST_MakePoint(110.4540, -7.6940)), 4326)),

(219, 2000219, 112, 115, 'Jl. Argomulyo - Ngemplak Selatan', 'tertiary', 4980, 40, 448, FALSE, FALSE, 'asphalt',
 FALSE, 0.12, 1, 0, 0, 1100, 16500, 'MER', 19.5, 'rendah',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(110.4780, -7.6560), ST_MakePoint(110.4540, -7.6940)), 4326))
ON CONFLICT (ruas_id) DO NOTHING;

-- Wilayah Desa (Poligon EPSG:4326)
INSERT INTO simpul.desa (
    desa_id, nama, kecamatan, kabupaten, provinsi,
    populasi, luas_km2, kepadatan_jiwa_km2, simpul_terdekat,
    jarak_faskes_m, jarak_evakuasi_m, jarak_gunung_m, kode_gunung_terdekat,
    indeks_keterisolasian, skor_risiko, geom, centroid
) VALUES
(
    '3404172004', 'Umbulharjo', 'Cangkringan', 'Sleman', 'DI Yogyakarta',
    4850, 8.26, 587.2, 103,
    6100, 2560, 5200, 'MER',
    84.0, 85.5,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(110.436 -7.575, 110.464 -7.575, 110.464 -7.615, 110.436 -7.615, 110.436 -7.575)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(110.450, -7.595), 4326)
),
(
    '3404172005', 'Glagaharjo', 'Cangkringan', 'Sleman', 'DI Yogyakarta',
    3920, 7.95, 493.1, 105,
    7400, 2480, 6100, 'MER',
    81.5, 82.0,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(110.464 -7.584, 110.488 -7.584, 110.488 -7.624, 110.464 -7.624, 110.464 -7.584)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(110.476, -7.604), 4326)
),
(
    '3404172003', 'Kepuharjo', 'Cangkringan', 'Sleman', 'DI Yogyakarta',
    3410, 8.75, 389.7, 107,
    4900, 1880, 8900, 'MER',
    63.0, 66.8,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(110.445 -7.615, 110.474 -7.615, 110.474 -7.645, 110.445 -7.645, 110.445 -7.615)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(110.459, -7.630), 4326)
),
(
    '3404162005', 'Hargobinangun', 'Pakem', 'Sleman', 'DI Yogyakarta',
    8620, 12.10, 712.4, 101,
    5580, 5580, 5900, 'MER',
    68.5, 72.4,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(110.408 -7.578, 110.436 -7.578, 110.436 -7.618, 110.408 -7.618, 110.408 -7.578)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(110.422, -7.598), 4326)
),
(
    '3404152004', 'Girikerto', 'Turi', 'Sleman', 'DI Yogyakarta',
    5600, 11.30, 495.6, 110,
    6250, 6250, 7400, 'MER',
    76.0, 75.2,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(110.382 -7.592, 110.408 -7.592, 110.408 -7.636, 110.382 -7.636, 110.382 -7.592)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(110.395, -7.614), 4326)
),
(
    '3404162003', 'Pakembinangun', 'Pakem', 'Sleman', 'DI Yogyakarta',
    7480, 6.42, 1165.1, 108,
    1200, 800, 11200, 'MER',
    24.0, 31.5,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(110.410 -7.624, 110.440 -7.624, 110.440 -7.658, 110.410 -7.658, 110.410 -7.624)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(110.425, -7.641), 4326)
),
(
    '3404172002', 'Wukirsari', 'Cangkringan', 'Sleman', 'DI Yogyakarta',
    10240, 14.56, 703.3, 111,
    3800, 900, 13500, 'MER',
    29.5, 34.0,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(110.442 -7.648, 110.472 -7.648, 110.472 -7.680, 110.442 -7.680, 110.442 -7.648)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(110.457, -7.664), 4326)
)
ON CONFLICT (desa_id) DO NOTHING;

-- Fasilitas Kritis (Faskes, Barak Evakuasi, Posko BPBD)
INSERT INTO simpul.fasilitas (fasilitas_id, osm_id, nama, kategori, subkategori, kapasitas, desa_id, simpul_terdekat, geom) VALUES
(1, 300001, 'RSUD Sleman', 'faskes', 'rumah_sakit', 320, NULL, 114, ST_SetSRID(ST_MakePoint(110.3885, -7.6778), 4326)),
(2, 300002, 'Puskesmas Pakem', 'faskes', 'puskesmas', 60, '3404162003', 108, ST_SetSRID(ST_MakePoint(110.4255, -7.6385), 4326)),
(3, 300003, 'Barak Pengungsian Glagaharjo', 'evakuasi', 'barak_pengungsian', 650, '3404172005', 106, ST_SetSRID(ST_MakePoint(110.4712, -7.6184), 4326)),
(4, 300004, 'Barak Pengungsian Brayut / Wukirsari', 'evakuasi', 'barak_pengungsian', 900, '3404172002', 111, ST_SetSRID(ST_MakePoint(110.4565, -7.6622), 4326)),
(5, 300005, 'Posko Induk BPBD Pakem', 'posko', 'posko_bencana', 150, '3404162003', 108, ST_SetSRID(ST_MakePoint(110.4246, -7.6376), 4326)),
(6, 300006, 'Barak Pengungsian Umbulharjo', 'evakuasi', 'barak_pengungsian', 500, '3404172004', 104, ST_SetSRID(ST_MakePoint(110.4514, -7.6085), 4326)),
(7, 300007, 'Gudang Logistik BPBD Ngemplak', 'logistik', 'gudang_logistik', 400, NULL, 115, ST_SetSRID(ST_MakePoint(110.4543, -7.6938), 4326))
ON CONFLICT (fasilitas_id) DO NOTHING;

SELECT setval(pg_get_serial_sequence('simpul.fasilitas', 'fasilitas_id'), COALESCE((SELECT MAX(fasilitas_id) FROM simpul.fasilitas), 1));

-- =============================================================================
-- DATA MULTI-WILAYAH INDONESIA (SEMERU, SINABUNG, KELUD, AGUNG)
-- Memungkinkan eksplorasi & simulasi keterputusan lintas provinsi di Indonesia
-- =============================================================================

UPDATE simpul.metadata_aoi
SET
    nama = 'Multi-Wilayah Gunung Api Indonesia (Merapi, Semeru, Sinabung, Kelud, Agung)',
    deskripsi = 'Cakupan analisis keterputusan jaringan jalan lintas wilayah gunung api aktif Indonesia: Sleman (DIY), Lumajang (Jatim), Karo (Sumut), Kediri/Blitar (Jatim), dan Karangasem (Bali).',
    diperbarui_pada = NOW()
WHERE id = 1;

-- Tambahan Gunung Api: Gunung Agung (Karangasem, Bali)
INSERT INTO simpul.gunung_api (
    kode_gunung, nama, provinsi, kabupaten, elevasi_mdpl,
    level_aktivitas, status_aktivitas, radius_bahaya_km,
    rekomendasi, laporan_terakhir, waktu_laporan, sumber, geom
) VALUES
(
    'AGU', 'Gunung Agung', 'Bali', 'Karangasem', 3142,
    2, 'Level II (Waspada)', 4.0,
    'Masyarakat, pendaki, dan wisatawan tidak beraktivitas di dalam zona perkiraan bahaya dalam radius 4 km dari Kawah Puncak Gunung Agung.',
    'Cuaca cerah hingga berawan, hembusan asap kawah putih tipis setinggi 50–150 m di atas puncak.',
    NOW() - INTERVAL '3 hours', 'MAGMA Indonesia (Seed Awal)',
    ST_SetSRID(ST_MakePoint(115.5083, -8.3433), 4326)
)
ON CONFLICT (kode_gunung) DO NOTHING;

-- -----------------------------------------------------------------------------
-- WILAYAH 2: GUNUNG SEMERU — LUMAJANG, JAWA TIMUR (Nodes 201..210, Ruas 301..312)
-- -----------------------------------------------------------------------------
INSERT INTO simpul.simpul_jalan (node_id, osm_id, derajat, elevasi_m, is_evakuasi, geom) VALUES
(201, 2100201, 1, 2100, FALSE, ST_SetSRID(ST_MakePoint(112.9480, -8.0150), 4326)), -- Ranupani (Senduro Utara)
(202, 2100202, 3,  620, TRUE,  ST_SetSRID(ST_MakePoint(113.0760, -8.1060), 4326)), -- Senduro
(203, 2100203, 1,  880, FALSE, ST_SetSRID(ST_MakePoint(112.9520, -8.1910), 4326)), -- Supiturang (Pronojiwo)
(204, 2100204, 2,  690, FALSE, ST_SetSRID(ST_MakePoint(112.9310, -8.2150), 4326)), -- Pronojiwo
(205, 2100205, 2,  520, FALSE, ST_SetSRID(ST_MakePoint(112.9780, -8.2030), 4326)), -- Barat Jembatan Gladak Perak
(206, 2100206, 3,  470, FALSE, ST_SetSRID(ST_MakePoint(113.0050, -8.1940), 4326)), -- Sumberwuluh (Timur Gladak Perak)
(207, 2100207, 3,  430, TRUE,  ST_SetSRID(ST_MakePoint(113.0280, -8.1720), 4326)), -- Penanggal (Barak Evakuasi)
(208, 2100208, 4,  340, TRUE,  ST_SetSRID(ST_MakePoint(113.0580, -8.1950), 4326)), -- Candipuro (Posko BPBD)
(209, 2100209, 3,  180, TRUE,  ST_SetSRID(ST_MakePoint(113.1180, -8.2100), 4326)), -- Pasirian (RSUD Pasirian)
(210, 2100210, 3,   85, TRUE,  ST_SetSRID(ST_MakePoint(113.1650, -8.1380), 4326))  -- Koridor Lumajang Selatan
ON CONFLICT (node_id) DO NOTHING;

INSERT INTO simpul.ruas_jalan (
    ruas_id, osm_id, u_node, v_node, nama, kelas_jalan,
    panjang_m, kecepatan_kmj, waktu_tempuh_detik, satu_arah, jembatan, permukaan,
    is_jembatan_kritis, betweenness_centrality, desa_terdampak, jiwa_terisolasi,
    fasilitas_terdampak, delta_jarak_rata_m, jarak_gunung_m, kode_gunung_terdekat,
    skor_kerentanan, kelas_kerentanan, geom
) VALUES
(301, 3100301, 201, 202, 'Jl. Ranupani - Senduro (Lereng Utara Semeru)', 'tertiary', 17300, 30, 2076, FALSE, TRUE, 'asphalt',
 TRUE,  0.22, 1, 1650, 0, 0, 10800, 'SEM', 78.5, 'kritis',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(112.9480, -8.0150), ST_MakePoint(113.0760, -8.1060)), 4326)),

(302, 3100302, 203, 204, 'Jl. Supiturang - Pronojiwo (Sektor Besuk Kobokan)', 'tertiary', 3620, 30, 434, FALSE, TRUE, 'asphalt',
 TRUE,  0.19, 1, 5840, 0, 0, 9600, 'SEM', 87.4, 'kritis',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(112.9520, -8.1910), ST_MakePoint(112.9310, -8.2150)), 4326)),

(303, 3100303, 204, 205, 'Jl. Nasional Pronojiwo - Barat Gladak Perak', 'primary', 5350, 45, 428, FALSE, FALSE, 'asphalt',
 TRUE,  0.34, 2, 12960, 0, 0, 11800, 'SEM', 89.2, 'kritis',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(112.9310, -8.2150), ST_MakePoint(112.9780, -8.2030)), 4326)),

(304, 3100304, 205, 206, 'Jembatan Gladak Perak (Lintas Besuk Kobokan)', 'trunk', 3150, 40, 284, FALSE, TRUE, 'asphalt',
 TRUE,  0.41, 2, 12960, 0, 0, 11400, 'SEM', 94.8, 'kritis',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(112.9780, -8.2030), ST_MakePoint(113.0050, -8.1940)), 4326)),

(305, 3100305, 206, 207, 'Jl. Sumberwuluh - Penanggal', 'secondary', 3510, 40, 316, FALSE, TRUE, 'asphalt',
 FALSE, 0.25, 1, 0, 1, 4800, 13200, 'SEM', 64.5, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(113.0050, -8.1940), ST_MakePoint(113.0280, -8.1720)), 4326)),

(306, 3100306, 206, 208, 'Jl. Raya Sumberwuluh - Candipuro', 'trunk', 5860, 50, 422, FALSE, FALSE, 'asphalt',
 FALSE, 0.36, 2, 0, 1, 5200, 14100, 'SEM', 68.0, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(113.0050, -8.1940), ST_MakePoint(113.0580, -8.1950)), 4326)),

(307, 3100307, 207, 208, 'Jl. Penanggal - Candipuro', 'secondary', 4180, 45, 334, FALSE, FALSE, 'asphalt',
 FALSE, 0.21, 1, 0, 0, 3100, 15400, 'SEM', 46.0, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(113.0280, -8.1720), ST_MakePoint(113.0580, -8.1950)), 4326)),

(308, 3100308, 207, 202, 'Jl. Penanggal - Senduro', 'secondary', 9050, 40, 815, FALSE, FALSE, 'asphalt',
 FALSE, 0.26, 2, 0, 1, 4300, 14800, 'SEM', 53.2, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(113.0280, -8.1720), ST_MakePoint(113.0760, -8.1060)), 4326)),

(309, 3100309, 208, 209, 'Jl. Raya Candipuro - Pasirian', 'trunk', 6820, 55, 446, FALSE, FALSE, 'asphalt',
 FALSE, 0.33, 2, 0, 1, 3500, 18900, 'SEM', 48.5, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(113.0580, -8.1950), ST_MakePoint(113.1180, -8.2100)), 4326)),

(310, 3100310, 202, 210, 'Jl. Senduro - Lumajang Selatan', 'primary', 10400, 50, 749, FALSE, FALSE, 'asphalt',
 FALSE, 0.24, 1, 0, 0, 2400, 21500, 'SEM', 32.0, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(113.0760, -8.1060), ST_MakePoint(113.1650, -8.1380)), 4326)),

(311, 3100311, 209, 210, 'Jl. Pasirian - Lumajang Selatan', 'primary', 9550, 55, 625, FALSE, FALSE, 'asphalt',
 FALSE, 0.22, 1, 0, 0, 2100, 23200, 'SEM', 27.4, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(113.1180, -8.2100), ST_MakePoint(113.1650, -8.1380)), 4326)),

(312, 3100312, 208, 210, 'Jl. Alternatif Candipuro - Lumajang', 'secondary', 13400, 45, 1072, FALSE, FALSE, 'asphalt',
 FALSE, 0.18, 1, 0, 0, 1900, 20400, 'SEM', 23.5, 'rendah',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(113.0580, -8.1950), ST_MakePoint(113.1650, -8.1380)), 4326))
ON CONFLICT (ruas_id) DO NOTHING;

INSERT INTO simpul.desa (
    desa_id, nama, kecamatan, kabupaten, provinsi,
    populasi, luas_km2, kepadatan_jiwa_km2, simpul_terdekat,
    jarak_faskes_m, jarak_evakuasi_m, jarak_gunung_m, kode_gunung_terdekat,
    indeks_keterisolasian, skor_risiko, geom, centroid
) VALUES
(
    '3508022005', 'Supiturang', 'Pronojiwo', 'Lumajang', 'Jawa Timur',
    5840, 16.40, 356.1, 203,
    24700, 15630, 9600, 'SEM',
    89.0, 88.2,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(112.936 -8.176, 112.972 -8.176, 112.972 -8.204, 112.936 -8.204, 112.936 -8.176)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(112.952, -8.191), 4326)
),
(
    '3508022003', 'Pronojiwo', 'Pronojiwo', 'Lumajang', 'Jawa Timur',
    7120, 18.20, 391.2, 204,
    21080, 12010, 12100, 'SEM',
    82.5, 81.0,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(112.912 -8.204, 112.956 -8.204, 112.956 -8.234, 112.912 -8.234, 112.912 -8.204)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(112.931, -8.215), 4326)
),
(
    '3508032004', 'Sumberwuluh', 'Candipuro', 'Lumajang', 'Jawa Timur',
    6480, 14.80, 437.8, 206,
    12680, 3510, 12900, 'SEM',
    68.0, 71.5,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(112.988 -8.180, 113.025 -8.180, 113.025 -8.210, 112.988 -8.210, 112.988 -8.180)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(113.005, -8.194), 4326)
),
(
    '3508112008', 'Ranupani', 'Senduro', 'Lumajang', 'Jawa Timur',
    1650, 24.50, 67.3, 201,
    27700, 17300, 10700, 'SEM',
    91.0, 79.4,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(112.930 -7.998, 112.968 -7.998, 112.968 -8.032, 112.930 -8.032, 112.930 -7.998)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(112.948, -8.015), 4326)
),
(
    '3508032005', 'Penanggal', 'Candipuro', 'Lumajang', 'Jawa Timur',
    8230, 13.90, 592.1, 207,
    11000, 500, 14200, 'SEM',
    38.0, 44.5,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(113.012 -8.156, 113.048 -8.156, 113.048 -8.186, 113.012 -8.186, 113.012 -8.156)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(113.028, -8.172), 4326)
)
ON CONFLICT (desa_id) DO NOTHING;

INSERT INTO simpul.fasilitas (fasilitas_id, osm_id, nama, kategori, subkategori, kapasitas, desa_id, simpul_terdekat, geom) VALUES
(8,  310008, 'RSUD Pasirian Lumajang', 'faskes', 'rumah_sakit', 240, NULL, 209, ST_SetSRID(ST_MakePoint(113.1185, -8.2102), 4326)),
(9,  310009, 'Posko Induk BPBD Candipuro', 'posko', 'posko_bencana', 200, NULL, 208, ST_SetSRID(ST_MakePoint(113.0584, -8.1952), 4326)),
(10, 310010, 'Barak Pengungsian Lapangan Penanggal', 'evakuasi', 'barak_pengungsian', 1200, '3508032005', 207, ST_SetSRID(ST_MakePoint(113.0285, -8.1722), 4326)),
(11, 310011, 'Puskesmas Senduro', 'faskes', 'puskesmas', 80, NULL, 202, ST_SetSRID(ST_MakePoint(113.0763, -8.1062), 4326))
ON CONFLICT (fasilitas_id) DO NOTHING;

-- -----------------------------------------------------------------------------
-- WILAYAH 3: GUNUNG SINABUNG — KARO, SUMATERA UTARA (Nodes 301..308, Ruas 401..410)
-- -----------------------------------------------------------------------------
INSERT INTO simpul.simpul_jalan (node_id, osm_id, derajat, elevasi_m, is_evakuasi, geom) VALUES
(301, 3200301, 1, 1340, FALSE, ST_SetSRID(ST_MakePoint(98.4350, 3.1880), 4326)), -- Naman Teran
(302, 3200302, 3, 1210, FALSE, ST_SetSRID(ST_MakePoint(98.4620, 3.1530), 4326)), -- Simpang Empat
(303, 3200303, 2, 1180, FALSE, ST_SetSRID(ST_MakePoint(98.3960, 3.1220), 4326)), -- Payung
(304, 3200304, 2, 1120, FALSE, ST_SetSRID(ST_MakePoint(98.3520, 3.1350), 4326)), -- Tiganderket
(305, 3200305, 1,  980, FALSE, ST_SetSRID(ST_MakePoint(98.2950, 3.1550), 4326)), -- Kutabuluh
(306, 3200306, 3, 1320, TRUE,  ST_SetSRID(ST_MakePoint(98.5080, 3.1850), 4326)), -- Berastagi (Evakuasi)
(307, 3200307, 4, 1200, TRUE,  ST_SetSRID(ST_MakePoint(98.4900, 3.1010), 4326)), -- Kabanjahe (RSU & Posko)
(308, 3200308, 2, 1150, TRUE,  ST_SetSRID(ST_MakePoint(98.5320, 3.0920), 4326))  -- Tigapanah
ON CONFLICT (node_id) DO NOTHING;

INSERT INTO simpul.ruas_jalan (
    ruas_id, osm_id, u_node, v_node, nama, kelas_jalan,
    panjang_m, kecepatan_kmj, waktu_tempuh_detik, satu_arah, jembatan, permukaan,
    is_jembatan_kritis, betweenness_centrality, desa_terdampak, jiwa_terisolasi,
    fasilitas_terdampak, delta_jarak_rata_m, jarak_gunung_m, kode_gunung_terdekat,
    skor_kerentanan, kelas_kerentanan, geom
) VALUES
(401, 4100401, 301, 302, 'Jl. Naman Teran - Simpang Empat', 'tertiary', 4920, 35, 506, FALSE, TRUE, 'asphalt',
 TRUE,  0.22, 1, 4650, 0, 0, 5100, 'SIN', 84.5, 'kritis',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(98.4350, 3.1880), ST_MakePoint(98.4620, 3.1530)), 4326)),

(402, 4100402, 305, 304, 'Jl. Kutabuluh - Tiganderket', 'tertiary', 6720, 35, 691, FALSE, TRUE, 'asphalt',
 TRUE,  0.19, 1, 3180, 0, 0, 7400, 'SIN', 77.2, 'kritis',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(98.2950, 3.1550), ST_MakePoint(98.3520, 3.1350)), 4326)),

(403, 4100403, 304, 303, 'Jl. Tiganderket - Payung (Lereng Selatan Sinabung)', 'secondary', 5100, 40, 459, FALSE, TRUE, 'asphalt',
 TRUE,  0.30, 2, 7420, 0, 0, 5800, 'SIN', 86.0, 'kritis',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(98.3520, 3.1350), ST_MakePoint(98.3960, 3.1220)), 4326)),

(404, 4100404, 303, 302, 'Jl. Payung - Simpang Empat', 'secondary', 8100, 45, 648, FALSE, FALSE, 'asphalt',
 FALSE, 0.28, 2, 0, 0, 5900, 6500, 'SIN', 66.8, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(98.3960, 3.1220), ST_MakePoint(98.4620, 3.1530)), 4326)),

(405, 4100405, 303, 307, 'Jl. Payung - Kabanjahe', 'primary', 10700, 50, 770, FALSE, FALSE, 'asphalt',
 FALSE, 0.34, 2, 0, 1, 4900, 8200, 'SIN', 61.5, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(98.3960, 3.1220), ST_MakePoint(98.4900, 3.1010)), 4326)),

(406, 4100406, 302, 306, 'Jl. Simpang Empat - Berastagi', 'primary', 6240, 50, 449, FALSE, FALSE, 'asphalt',
 FALSE, 0.31, 2, 0, 1, 3800, 9900, 'SIN', 52.0, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(98.4620, 3.1530), ST_MakePoint(98.5080, 3.1850)), 4326)),

(407, 4100407, 302, 307, 'Jl. Simpang Empat - Kabanjahe', 'primary', 6580, 50, 474, FALSE, FALSE, 'asphalt',
 FALSE, 0.29, 2, 0, 1, 3400, 10200, 'SIN', 47.5, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(98.4620, 3.1530), ST_MakePoint(98.4900, 3.1010)), 4326)),

(408, 4100408, 306, 307, 'Jl. Raya Berastagi - Kabanjahe', 'trunk', 9550, 55, 625, FALSE, FALSE, 'asphalt',
 FALSE, 0.37, 2, 0, 1, 2700, 13400, 'SIN', 38.0, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(98.5080, 3.1850), ST_MakePoint(98.4900, 3.1010)), 4326)),

(409, 4100409, 307, 308, 'Jl. Kabanjahe - Tigapanah', 'primary', 4780, 50, 344, FALSE, FALSE, 'asphalt',
 FALSE, 0.17, 1, 0, 0, 1800, 16500, 'SIN', 24.0, 'rendah',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(98.4900, 3.1010), ST_MakePoint(98.5320, 3.0920)), 4326)),

(410, 4100410, 306, 308, 'Jl. Lingkar Timur Berastagi - Tigapanah', 'secondary', 10650, 45, 852, FALSE, FALSE, 'asphalt',
 FALSE, 0.15, 1, 0, 0, 1600, 17200, 'SIN', 21.5, 'rendah',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(98.5080, 3.1850), ST_MakePoint(98.5320, 3.0920)), 4326))
ON CONFLICT (ruas_id) DO NOTHING;

INSERT INTO simpul.desa (
    desa_id, nama, kecamatan, kabupaten, provinsi,
    populasi, luas_km2, kepadatan_jiwa_km2, simpul_terdekat,
    jarak_faskes_m, jarak_evakuasi_m, jarak_gunung_m, kode_gunung_terdekat,
    indeks_keterisolasian, skor_risiko, geom, centroid
) VALUES
(
    '1206162001', 'Naman Teran', 'Naman Teran', 'Karo', 'Sumatera Utara',
    4650, 9.80, 474.5, 301,
    11500, 11160, 5100, 'SIN',
    86.0, 84.5,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(98.418 3.172, 98.452 3.172, 98.452 3.204, 98.418 3.204, 98.418 3.172)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(98.435, 3.188), 4326)
),
(
    '1206082003', 'Payung', 'Payung', 'Karo', 'Sumatera Utara',
    5210, 11.40, 457.0, 303,
    10700, 10700, 5350, 'SIN',
    71.5, 76.2,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(98.378 3.106, 98.416 3.106, 98.416 3.138, 98.378 3.138, 98.378 3.106)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(98.396, 3.122), 4326)
),
(
    '1206172002', 'Tiganderket', 'Tiganderket', 'Karo', 'Sumatera Utara',
    4240, 12.60, 336.5, 304,
    15800, 15800, 5900, 'SIN',
    82.0, 81.4,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(98.334 3.120, 98.372 3.120, 98.372 3.152, 98.334 3.152, 98.334 3.120)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(98.352, 3.135), 4326)
),
(
    '1206142004', 'Kutabuluh', 'Kutabuluh', 'Karo', 'Sumatera Utara',
    3180, 14.10, 225.5, 305,
    22520, 22520, 10900, 'SIN',
    78.0, 69.5,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(98.278 3.138, 98.316 3.138, 98.316 3.172, 98.278 3.172, 98.278 3.138)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(98.295, 3.155), 4326)
)
ON CONFLICT (desa_id) DO NOTHING;

INSERT INTO simpul.fasilitas (fasilitas_id, osm_id, nama, kategori, subkategori, kapasitas, desa_id, simpul_terdekat, geom) VALUES
(12, 320012, 'RSU Kabanjahe', 'faskes', 'rumah_sakit', 280, NULL, 307, ST_SetSRID(ST_MakePoint(98.4905, 3.1014), 4326)),
(13, 320013, 'Posko BPBD Kabupaten Karo', 'posko', 'posko_bencana', 180, NULL, 307, ST_SetSRID(ST_MakePoint(98.4892, 3.1005), 4326)),
(14, 320014, 'Barak Pengungsian Berastagi', 'evakuasi', 'barak_pengungsian', 1100, NULL, 306, ST_SetSRID(ST_MakePoint(98.5084, 3.1852), 4326))
ON CONFLICT (fasilitas_id) DO NOTHING;

-- -----------------------------------------------------------------------------
-- WILAYAH 4: GUNUNG KELUD — KEDIRI / BLITAR, JAWA TIMUR (Nodes 401..408, Ruas 501..510)
-- -----------------------------------------------------------------------------
INSERT INTO simpul.simpul_jalan (node_id, osm_id, derajat, elevasi_m, is_evakuasi, geom) VALUES
(401, 4200401, 1,  890, FALSE, ST_SetSRID(ST_MakePoint(112.2480, -7.9210), 4326)), -- Sugihwaras Atas (Jalur Kawah)
(402, 4200402, 3,  560, FALSE, ST_SetSRID(ST_MakePoint(112.2260, -7.9480), 4326)), -- Ngancar / Sempu
(403, 4200403, 3,  420, FALSE, ST_SetSRID(ST_MakePoint(112.1920, -7.9680), 4326)), -- Pandantoyo
(404, 4200404, 4,  210, TRUE,  ST_SetSRID(ST_MakePoint(112.1260, -7.9200), 4326)), -- Wates (Barak Evakuasi)
(405, 4200405, 3,  320, FALSE, ST_SetSRID(ST_MakePoint(112.2880, -7.8320), 4326)), -- Kepung
(406, 4200406, 3,  140, TRUE,  ST_SetSRID(ST_MakePoint(112.1960, -7.7680), 4326)), -- Pare (RSUD Pare)
(407, 4200407, 3,  310, FALSE, ST_SetSRID(ST_MakePoint(112.2120, -8.0360), 4326)), -- Nglegok (Blitar)
(408, 4200408, 2,  165, TRUE,  ST_SetSRID(ST_MakePoint(112.1680, -8.0950), 4326))  -- Blitar Kota (RSUD Mardi Waluyo)
ON CONFLICT (node_id) DO NOTHING;

INSERT INTO simpul.ruas_jalan (
    ruas_id, osm_id, u_node, v_node, nama, kelas_jalan,
    panjang_m, kecepatan_kmj, waktu_tempuh_detik, satu_arah, jembatan, permukaan,
    is_jembatan_kritis, betweenness_centrality, desa_terdampak, jiwa_terisolasi,
    fasilitas_terdampak, delta_jarak_rata_m, jarak_gunung_m, kode_gunung_terdekat,
    skor_kerentanan, kelas_kerentanan, geom
) VALUES
(501, 5100501, 401, 402, 'Jl. Wisata Kawah Kelud - Sugihwaras', 'tertiary', 3850, 30, 462, FALSE, TRUE, 'asphalt',
 TRUE,  0.20, 1, 5120, 0, 0, 6700, 'KEL', 81.0, 'kritis',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(112.2480, -7.9210), ST_MakePoint(112.2260, -7.9480)), 4326)),

(502, 5100502, 402, 403, 'Jl. Ngancar - Pandantoyo', 'secondary', 4350, 40, 392, FALSE, TRUE, 'asphalt',
 FALSE, 0.29, 2, 0, 0, 5600, 9200, 'KEL', 61.2, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(112.2260, -7.9480), ST_MakePoint(112.1920, -7.9680)), 4326)),

(503, 5100503, 402, 404, 'Jl. Raya Ngancar - Wates', 'primary', 11450, 50, 824, FALSE, FALSE, 'asphalt',
 FALSE, 0.34, 2, 0, 1, 4800, 11800, 'KEL', 56.5, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(112.2260, -7.9480), ST_MakePoint(112.1260, -7.9200)), 4326)),

(504, 5100504, 403, 404, 'Jl. Pandantoyo - Wates', 'secondary', 9020, 45, 722, FALSE, FALSE, 'asphalt',
 FALSE, 0.25, 1, 0, 0, 3400, 14100, 'KEL', 44.0, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(112.1920, -7.9680), ST_MakePoint(112.1260, -7.9200)), 4326)),

(505, 5100505, 402, 405, 'Jl. Lereng Utara Kelud (Ngancar - Kepung)', 'secondary', 14600, 40, 1314, FALSE, TRUE, 'asphalt',
 FALSE, 0.27, 2, 0, 0, 6200, 8800, 'KEL', 64.5, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(112.2260, -7.9480), ST_MakePoint(112.2880, -7.8320)), 4326)),

(506, 5100506, 405, 406, 'Jl. Kepung - Pare', 'primary', 12400, 50, 893, FALSE, FALSE, 'asphalt',
 FALSE, 0.26, 1, 0, 1, 3100, 14900, 'KEL', 38.5, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(112.2880, -7.8320), ST_MakePoint(112.1960, -7.7680)), 4326)),

(507, 5100507, 404, 406, 'Jl. Wates - Pare', 'trunk', 18600, 55, 1217, FALSE, FALSE, 'asphalt',
 FALSE, 0.30, 1, 0, 0, 2200, 19200, 'KEL', 26.0, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(112.1260, -7.9200), ST_MakePoint(112.1960, -7.7680)), 4326)),

(508, 5100508, 403, 407, 'Jl. Pandantoyo - Nglegok (Blitar)', 'secondary', 7850, 45, 628, FALSE, TRUE, 'asphalt',
 FALSE, 0.24, 2, 0, 0, 3900, 12800, 'KEL', 49.0, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(112.1920, -7.9680), ST_MakePoint(112.2120, -8.0360)), 4326)),

(509, 5100509, 407, 408, 'Jl. Nglegok - Blitar Kota', 'primary', 8160, 50, 588, FALSE, FALSE, 'asphalt',
 FALSE, 0.23, 1, 0, 1, 2100, 16900, 'KEL', 29.5, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(112.2120, -8.0360), ST_MakePoint(112.1680, -8.0950)), 4326)),

(510, 5100510, 404, 408, 'Jl. Koridor Barat Wates - Blitar', 'primary', 19950, 55, 1306, FALSE, FALSE, 'asphalt',
 FALSE, 0.16, 1, 0, 0, 1500, 21400, 'KEL', 20.5, 'rendah',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(112.1260, -7.9200), ST_MakePoint(112.1680, -8.0950)), 4326))
ON CONFLICT (ruas_id) DO NOTHING;

INSERT INTO simpul.desa (
    desa_id, nama, kecamatan, kabupaten, provinsi,
    populasi, luas_km2, kepadatan_jiwa_km2, simpul_terdekat,
    jarak_faskes_m, jarak_evakuasi_m, jarak_gunung_m, kode_gunung_terdekat,
    indeks_keterisolasian, skor_risiko, geom, centroid
) VALUES
(
    '3506062001', 'Sugihwaras', 'Ngancar', 'Kediri', 'Jawa Timur',
    5120, 15.20, 336.8, 401,
    30850, 15300, 6700, 'KEL',
    82.0, 77.5,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(112.230 -7.905, 112.266 -7.905, 112.266 -7.938, 112.230 -7.938, 112.230 -7.905)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(112.248, -7.921), 4326)
),
(
    '3506062005', 'Pandantoyo', 'Ngancar', 'Kediri', 'Jawa Timur',
    4780, 11.90, 401.7, 403,
    16010, 9020, 13400, 'KEL',
    52.0, 54.0,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(112.174 -7.952, 112.210 -7.952, 112.210 -7.984, 112.174 -7.984, 112.174 -7.952)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(112.192, -7.968), 4326)
),
(
    '3506182002', 'Kepung', 'Kepung', 'Kediri', 'Jawa Timur',
    7650, 16.50, 463.6, 405,
    12400, 12400, 11100, 'KEL',
    49.5, 56.8,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(112.268 -7.815, 112.308 -7.815, 112.308 -7.849, 112.268 -7.849, 112.268 -7.815)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(112.288, -7.832), 4326)
)
ON CONFLICT (desa_id) DO NOTHING;

INSERT INTO simpul.fasilitas (fasilitas_id, osm_id, nama, kategori, subkategori, kapasitas, desa_id, simpul_terdekat, geom) VALUES
(15, 420015, 'RSUD Kabupaten Kediri (Pare)', 'faskes', 'rumah_sakit', 350, NULL, 406, ST_SetSRID(ST_MakePoint(112.1965, -7.7683), 4326)),
(16, 420016, 'Barak Pengungsian Wates', 'evakuasi', 'barak_pengungsian', 950, NULL, 404, ST_SetSRID(ST_MakePoint(112.1264, -7.9203), 4326)),
(17, 420017, 'RSUD Mardi Waluyo Blitar', 'faskes', 'rumah_sakit', 300, NULL, 408, ST_SetSRID(ST_MakePoint(112.1684, -8.0952), 4326))
ON CONFLICT (fasilitas_id) DO NOTHING;

-- -----------------------------------------------------------------------------
-- WILAYAH 5: GUNUNG AGUNG — KARANGASEM, BALI (Nodes 501..508, Ruas 601..610)
-- -----------------------------------------------------------------------------
INSERT INTO simpul.simpul_jalan (node_id, osm_id, derajat, elevasi_m, is_evakuasi, geom) VALUES
(501, 5200501, 1,  960, FALSE, ST_SetSRID(ST_MakePoint(115.4510, -8.3740), 4326)), -- Besakih
(502, 5200502, 2,  740, FALSE, ST_SetSRID(ST_MakePoint(115.4890, -8.4040), 4326)), -- Sebudi
(503, 5200503, 3,  480, TRUE,  ST_SetSRID(ST_MakePoint(115.4320, -8.4260), 4326)), -- Rendang (Posko Evakuasi)
(504, 5200504, 4,  410, FALSE, ST_SetSRID(ST_MakePoint(115.4880, -8.4420), 4326)), -- Selat
(505, 5200505, 3,  290, FALSE, ST_SetSRID(ST_MakePoint(115.5440, -8.4410), 4326)), -- Bebandem
(506, 5200506, 1,  350, FALSE, ST_SetSRID(ST_MakePoint(115.5660, -8.2680), 4326)), -- Ban / Kubu
(507, 5200507, 3,  120, TRUE,  ST_SetSRID(ST_MakePoint(115.6120, -8.4480), 4326)), -- Amlapura (RSUD Karangasem)
(508, 5200508, 3,  250, TRUE,  ST_SetSRID(ST_MakePoint(115.4460, -8.4780), 4326))  -- Sidemen (Evakuasi Selatan)
ON CONFLICT (node_id) DO NOTHING;

INSERT INTO simpul.ruas_jalan (
    ruas_id, osm_id, u_node, v_node, nama, kelas_jalan,
    panjang_m, kecepatan_kmj, waktu_tempuh_detik, satu_arah, jembatan, permukaan,
    is_jembatan_kritis, betweenness_centrality, desa_terdampak, jiwa_terisolasi,
    fasilitas_terdampak, delta_jarak_rata_m, jarak_gunung_m, kode_gunung_terdekat,
    skor_kerentanan, kelas_kerentanan, geom
) VALUES
(601, 6100601, 501, 503, 'Jl. Raya Besakih - Rendang', 'secondary', 6150, 35, 633, FALSE, TRUE, 'asphalt',
 TRUE,  0.22, 1, 6340, 0, 0, 7100, 'AGU', 85.4, 'kritis',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(115.4510, -8.3740), ST_MakePoint(115.4320, -8.4260)), 4326)),

(602, 6100602, 502, 504, 'Jl. Sebudi - Selat (Lereng Selatan Agung)', 'tertiary', 4220, 35, 434, FALSE, TRUE, 'asphalt',
 FALSE, 0.24, 1, 0, 0, 5100, 6900, 'AGU', 68.5, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(115.4890, -8.4040), ST_MakePoint(115.4880, -8.4420)), 4326)),

(603, 6100603, 502, 505, 'Jl. Sebudi - Bebandem', 'tertiary', 7310, 35, 752, FALSE, FALSE, 'asphalt',
 FALSE, 0.19, 1, 0, 0, 4200, 8100, 'AGU', 57.0, 'tinggi',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(115.4890, -8.4040), ST_MakePoint(115.5440, -8.4410)), 4326)),

(604, 6100604, 506, 507, 'Jl. Kubu / Ban - Amlapura (Pesisir Utara)', 'primary', 20600, 45, 1648, FALSE, TRUE, 'asphalt',
 TRUE,  0.26, 1, 7950, 0, 0, 10400, 'AGU', 81.8, 'kritis',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(115.5660, -8.2680), ST_MakePoint(115.6120, -8.4480)), 4326)),

(605, 6100605, 503, 504, 'Jl. Rendang - Selat', 'secondary', 6420, 45, 514, FALSE, FALSE, 'asphalt',
 FALSE, 0.28, 2, 0, 1, 3700, 10800, 'AGU', 49.5, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(115.4320, -8.4260), ST_MakePoint(115.4880, -8.4420)), 4326)),

(606, 6100606, 504, 505, 'Jl. Selat - Bebandem', 'secondary', 6180, 45, 494, FALSE, FALSE, 'asphalt',
 FALSE, 0.26, 2, 0, 0, 3200, 11400, 'AGU', 45.2, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(115.4880, -8.4420), ST_MakePoint(115.5440, -8.4410)), 4326)),

(607, 6100607, 505, 507, 'Jl. Raya Bebandem - Amlapura', 'primary', 7540, 50, 543, FALSE, FALSE, 'asphalt',
 FALSE, 0.31, 2, 0, 1, 2800, 13800, 'AGU', 42.0, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(115.5440, -8.4410), ST_MakePoint(115.6120, -8.4480)), 4326)),

(608, 6100608, 503, 508, 'Jl. Rendang - Sidemen', 'secondary', 5980, 45, 478, FALSE, FALSE, 'asphalt',
 FALSE, 0.21, 1, 0, 0, 2300, 13600, 'AGU', 31.0, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(115.4320, -8.4260), ST_MakePoint(115.4460, -8.4780)), 4326)),

(609, 6100609, 504, 508, 'Jl. Selat - Sidemen', 'secondary', 6100, 45, 488, FALSE, FALSE, 'asphalt',
 FALSE, 0.19, 1, 0, 0, 2100, 13900, 'AGU', 28.5, 'sedang',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(115.4880, -8.4420), ST_MakePoint(115.4460, -8.4780)), 4326)),

(610, 6100610, 508, 507, 'Jl. Koridor Selatan Sidemen - Amlapura', 'primary', 18600, 50, 1339, FALSE, FALSE, 'asphalt',
 FALSE, 0.17, 1, 0, 0, 1700, 17800, 'AGU', 22.0, 'rendah',
 ST_SetSRID(ST_MakeLine(ST_MakePoint(115.4460, -8.4780), ST_MakePoint(115.6120, -8.4480)), 4326))
ON CONFLICT (ruas_id) DO NOTHING;

INSERT INTO simpul.desa (
    desa_id, nama, kecamatan, kabupaten, provinsi,
    populasi, luas_km2, kepadatan_jiwa_km2, simpul_terdekat,
    jarak_faskes_m, jarak_evakuasi_m, jarak_gunung_m, kode_gunung_terdekat,
    indeks_keterisolasian, skor_risiko, geom, centroid
) VALUES
(
    '5107012006', 'Besakih', 'Rendang', 'Karangasem', 'Bali',
    6340, 21.80, 290.8, 501,
    26290, 6150, 7100, 'AGU',
    85.0, 82.6,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(115.432 -8.356, 115.470 -8.356, 115.470 -8.392, 115.432 -8.392, 115.432 -8.356)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(115.451, -8.374), 4326)
),
(
    '5107072004', 'Sebudi', 'Selat', 'Karangasem', 'Bali',
    5490, 16.40, 334.8, 502,
    14850, 10640, 7000, 'AGU',
    68.5, 72.8,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(115.470 -8.388, 115.508 -8.388, 115.508 -8.420, 115.470 -8.420, 115.470 -8.388)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(115.489, -8.404), 4326)
),
(
    '5107082001', 'Ban', 'Kubu', 'Karangasem', 'Bali',
    7950, 28.40, 279.9, 506,
    20600, 20600, 10400, 'AGU',
    87.0, 80.5,
    ST_Multi(ST_SetSRID(ST_MakePolygon(ST_GeomFromText(
        'LINESTRING(115.545 -8.248, 115.588 -8.248, 115.588 -8.288, 115.545 -8.288, 115.545 -8.248)'
    )), 4326)),
    ST_SetSRID(ST_MakePoint(115.566, -8.268), 4326)
)
ON CONFLICT (desa_id) DO NOTHING;

INSERT INTO simpul.fasilitas (fasilitas_id, osm_id, nama, kategori, subkategori, kapasitas, desa_id, simpul_terdekat, geom) VALUES
(18, 520018, 'RSUD Karangasem (Amlapura)', 'faskes', 'rumah_sakit', 290, NULL, 507, ST_SetSRID(ST_MakePoint(115.6124, -8.4482), 4326)),
(19, 520019, 'Posko Pengungsian Rendang', 'evakuasi', 'barak_pengungsian', 1000, NULL, 503, ST_SetSRID(ST_MakePoint(115.4323, -8.4262), 4326)),
(20, 520020, 'Barak Evakuasi Sidemen', 'evakuasi', 'barak_pengungsian', 750, NULL, 508, ST_SetSRID(ST_MakePoint(115.4463, -8.4782), 4326))
ON CONFLICT (fasilitas_id) DO NOTHING;

SELECT setval(pg_get_serial_sequence('simpul.fasilitas', 'fasilitas_id'), COALESCE((SELECT MAX(fasilitas_id) FROM simpul.fasilitas), 1));
