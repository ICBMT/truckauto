"""
Central configuration, validated at startup.

Every value can be set via environment variable or a `.env` file. Anything invalid
fails fast at boot rather than at 2am inside a harvest job.
"""
from __future__ import annotations

from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---- core ----
    app_name: str = "TruckAuto"
    version: str = "3.0.0"
    environment: str = "production"          # production | staging | development
    debug: bool = False
    host: str = "0.0.0.0"
    port: int = 8000
    workers: int = 1
    log_level: str = "INFO"
    log_json: bool = False

    database_url: str = "sqlite:///./truckauto.db"
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_echo: bool = False

    # ---- data sources ----
    fmcsa_webkey: str = ""
    fmcsa_base_url: str = "https://mobile.fmcsa.dot.gov/qc/services"
    fmcsa_timeout: float = 25.0
    fmcsa_max_retries: int = 3
    fmcsa_backoff_base: float = 1.5
    fmcsa_rate_per_sec: float = 0.9            # requests/sec cap (API is throttled)
    fmcsa_cache_ttl: int = 86400               # seconds
    fmcsa_page_size: int = 50

    census_dir: Path = Path("data/census")
    census_max_file_mb: int = 2048

    # ---- contact scoring ----
    enable_dns_checks: bool = True
    dns_timeout: float = 3.0
    dns_cache_ttl: int = 21600
    accept_landlines: bool = True
    accept_voip: bool = True
    accept_toll_free: bool = False

    # ---- automation ----
    automation_enabled: bool = True
    rescore_interval_hours: float = 6.0

    # ---- branding ----
    company_name: str = "TruckAuto Dispatch"
    dispatcher_name: str = "Dispatch Team"

    # ---- security / server ----
    cors_origins: str = ""
    enable_docs: bool = True
    api_key: str = ""                          # optional shared secret for write routes
    max_upload_mb: int = 128

    @field_validator("environment")
    @classmethod
    def _env(cls, v: str) -> str:
        allowed = {"production", "staging", "development"}
        v = (v or "production").strip().lower()
        if v not in allowed:
            raise ValueError(f"environment must be one of {sorted(allowed)}")
        return v

    @field_validator("port")
    @classmethod
    def _port(cls, v: int) -> int:
        if not (1 <= v <= 65535):
            raise ValueError("port must be between 1 and 65535")
        return v

    @field_validator("workers")
    @classmethod
    def _workers(cls, v: int) -> int:
        if v < 1:
            raise ValueError("workers must be >= 1")
        return v

    @field_validator("fmcsa_rate_per_sec")
    @classmethod
    def _rate(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("fmcsa_rate_per_sec must be > 0")
        return v

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def fmcsa_configured(self) -> bool:
        return bool(self.fmcsa_webkey.strip())

    @property
    def docs_url(self) -> str | None:
        return "/docs" if self.enable_docs else None


settings = Settings()
