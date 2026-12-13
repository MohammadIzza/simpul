"""Router katalog layer spasial MVT & GeoJSON (`/api/layers`)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.db import get_pool

router = APIRouter(prefix="/api/layers", tags=["Layers"])

LAYER_CATALOG = [
    {
        "id": "desa",
        "nama": "Batas Desa & Risiko Keterisolasian",
        "tipe": "fill",
        "tile_url": "/tiles/desa/{z}/{x}/{y}.mvt",
        "source_layer": "desa",
        "minzoom": 6,
        "maxzoom": 16,
    },
    {
        "id": "zona_bahaya",
        "nama": "Radius Bahaya Gunung Api MAGMA",
        "tipe": "fill",
        "tile_url": "/tiles/zona_bahaya/{z}/{x}/{y}.mvt",
        "source_layer": "zona_bahaya",
        "minzoom": 5,
        "maxzoom": 16,
    },
    {
        "id": "ruas_jalan",
        "nama": "Jaringan Jalan & Skor Kerentanan",
        "tipe": "line",
        "tile_url": "/tiles/ruas_jalan/{z}/{x}/{y}.mvt",
        "source_layer": "ruas_jalan",
        "minzoom": 7,
        "maxzoom": 16,
    },
    {
        "id": "fasilitas",
        "nama": "Fasilitas Kritis (Faskes, Evakuasi, Posko)",
        "tipe": "circle",
        "tile_url": "/tiles/fasilitas/{z}/{x}/{y}.mvt",
        "source_layer": "fasilitas",
        "minzoom": 7,
        "maxzoom": 16,
    },
    {
        "id": "gunung_api",
        "nama": "Titik Gunung Api MAGMA Indonesia",
        "tipe": "circle",
        "tile_url": "/tiles/gunung_api/{z}/{x}/{y}.mvt",
        "source_layer": "gunung_api",
        "minzoom": 4,
        "maxzoom": 16,
    },
]

GEOJSON_QUERIES: dict[str, str] = {
    "ruas_jalan": """
        SELECT jsonb_build_object(
            'type', 'FeatureCollection',
            'features', COALESCE(jsonb_agg(
                jsonb_build_object(
                    'type', 'Feature',
                    'id', ruas_id,
                    'geometry', ST_AsGeoJSON(geom)::jsonb,
                    'properties', jsonb_build_object(
                        'ruas_id', ruas_id,
                        'nama', nama,
                        'kelas_jalan', kelas_jalan,
                        'panjang_m', panjang_m,
                        'is_jembatan_kritis', is_jembatan_kritis,
                        'jiwa_terisolasi', jiwa_terisolasi,
                        'skor_kerentanan', skor_kerentanan,
                        'kelas_kerentanan', kelas_kerentanan
                    )
                )
            ), '[]'::jsonb)
        ) AS fc
        FROM simpul.ruas_jalan;
    """,
    "desa": """
        SELECT jsonb_build_object(
            'type', 'FeatureCollection',
            'features', COALESCE(jsonb_agg(
                jsonb_build_object(
                    'type', 'Feature',
                    'id', desa_id,
                    'geometry', ST_AsGeoJSON(geom)::jsonb,
                    'properties', jsonb_build_object(
                        'desa_id', desa_id,
                        'nama', nama,
                        'kecamatan', kecamatan,
                        'populasi', populasi,
                        'indeks_keterisolasian', indeks_keterisolasian,
                        'skor_risiko', skor_risiko
                    )
                )
            ), '[]'::jsonb)
        ) AS fc
        FROM simpul.desa;
    """,
    "fasilitas": """
        SELECT jsonb_build_object(
            'type', 'FeatureCollection',
            'features', COALESCE(jsonb_agg(
                jsonb_build_object(
                    'type', 'Feature',
                    'id', fasilitas_id,
                    'geometry', ST_AsGeoJSON(geom)::jsonb,
                    'properties', jsonb_build_object(
                        'fasilitas_id', fasilitas_id,
                        'nama', nama,
                        'kategori', kategori,
                        'subkategori', subkategori,
                        'kapasitas', kapasitas
                    )
                )
            ), '[]'::jsonb)
        ) AS fc
        FROM simpul.fasilitas;
    """,
    "gunung_api": """
        SELECT jsonb_build_object(
            'type', 'FeatureCollection',
            'features', COALESCE(jsonb_agg(
                jsonb_build_object(
                    'type', 'Feature',
                    'id', kode_gunung,
                    'geometry', ST_AsGeoJSON(geom)::jsonb,
                    'properties', jsonb_build_object(
                        'kode_gunung', kode_gunung,
                        'nama', nama,
                        'level_aktivitas', level_aktivitas,
                        'status_aktivitas', status_aktivitas,
                        'radius_bahaya_km', radius_bahaya_km
                    )
                )
            ), '[]'::jsonb)
        ) AS fc
        FROM simpul.gunung_api;
    """,
}


@router.get("")
async def list_layers():
    return {
        "basemap": {
            "format": "pmtiles",
            "url": "/basemap/aoi.pmtiles",
            "range_requests": True,
        },
        "vector_tiles": LAYER_CATALOG,
    }


@router.get("/{layer_name}.geojson")
async def get_layer_geojson(layer_name: str):
    sql = GEOJSON_QUERIES.get(layer_name)
    if sql is None:
        raise HTTPException(status_code=404, detail=f"Layer GeoJSON '{layer_name}' tidak tersedia.")

    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(sql)
            row = await cur.fetchone()
    return row["fc"] if row and row.get("fc") else {"type": "FeatureCollection", "features": []}
