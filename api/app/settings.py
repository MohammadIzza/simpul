"""Konfigurasi aplikasi SIMPUL API berbasis pydantic-settings."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "SIMPUL API"
    app_version: str = "1.0.0"
    app_env: str = "production"
    log_level: str = "info"

    # PostgreSQL + PostGIS (juga menyimpan token & cache MAGMA; tanpa Redis)
    database_url: str = "postgresql://simpul:simpul_dev_password@db:5432/simpul"
    db_pool_min_size: int = 2
    db_pool_max_size: int = 10

    # Integrasi MAGMA Indonesia (PVMBG / ESDM)
    # Kredensial hanya dari env, tidak pernah dikirim ke klien
    magma_base_url: str = "https://vsi.esdm.go.id/data"
    magma_app_id: str = ""
    magma_secret_key: str = ""
    magma_min_interval_seconds: float = Field(default=3.0, ge=3.0)  # aturan panitia: >= 3 detik
    magma_sync_interval_minutes: int = Field(default=5, ge=1)
    magma_cache_ttl_seconds: int = 300           # cache dianggap segar 5 menit
    magma_basi_maks_seconds: int = 24 * 3600      # boleh tampil sebagai basi sampai 24 jam
    magma_timeout_seconds: float = 15.0

    # Administrasi & Tile caching
    admin_token: str = "simpul-admin-dev-token"
    tile_cache_max_age: int = 3600

    # Job analisis (Langkah 5) [ASUMSI, dapat diatur lewat env]
    analisis_kandidat_detour: int = 150
    analisis_sampel_betweenness: int = 200
    analisis_desa_terdampak_maks: int = 1000


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
