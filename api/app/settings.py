"""Konfigurasi aplikasi SIMPUL API berbasis pydantic-settings."""

from __future__ import annotations

from functools import lru_cache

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
    magma_base_url: str = "https://magma.esdm.go.id"
    magma_api_username: str = ""
    magma_api_password: str = ""
    magma_sync_interval_minutes: int = 15
    magma_cache_ttl_seconds: int = 900
    magma_timeout_seconds: float = 15.0

    # Administrasi & Tile caching
    admin_api_key: str = "simpul-admin-dev-key"
    tile_cache_max_age: int = 300


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
