from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="REFORMAT_", env_file=".env", extra="ignore")

    data_dir: Path = Path("data")
    frontend_dir: Path = Path("frontend/dist")
    secure_cookies: bool = True
    metrics_enabled: bool = False
    metrics_host: str = "127.0.0.1"
    metrics_port: int = Field(default=9091, ge=1, le=65535)
    trusted_proxy_networks: str = ""
    session_ttl_seconds: int = Field(default=604800, ge=3600)
    job_ttl_seconds: int = Field(default=3600, ge=60)
    cleanup_interval_seconds: int = Field(default=60, ge=1)
    max_upload_bytes: int = Field(default=50 * 1024 * 1024, ge=1)
    max_batch_bytes: int = Field(default=200 * 1024 * 1024, ge=1)
    max_files: int = Field(default=50, ge=1)
    max_decoded_pixels: int = Field(default=16_000_000, ge=1)
    max_pdf_pages: int = Field(default=100, ge=1)
    max_runtime_seconds: int = Field(default=120, ge=1)
    max_output_bytes: int = Field(default=200 * 1024 * 1024, ge=1)
    max_workers: int = Field(default=1, ge=1, le=8)
    max_queued_jobs: int = Field(default=20, ge=1)

    max_session_jobs: int = Field(default=50, ge=1)
    max_stored_jobs: int = Field(default=200, ge=1)
    max_session_bytes: int = Field(default=400 * 1024 * 1024, ge=1)
    min_free_disk_bytes: int = Field(default=512 * 1024 * 1024, ge=0)
    worker_memory_mb: int = Field(default=512, ge=128)
    upload_timeout_seconds: int = Field(default=60, ge=1)
    max_requests_per_minute: int = Field(default=120, ge=1)
    max_uploads_per_minute: int = Field(default=20, ge=1)

    def public_limits(self) -> dict[str, int]:
        return {key: value for key, value in self.model_dump().items() if key.startswith("max_")}
