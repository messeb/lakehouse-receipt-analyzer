"""Runtime configuration from environment variables (prefix `RA_`) and an optional `.env` file."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Backend(StrEnum):
    LOCAL = "local"  # DuckDB file + local folder
    DATABRICKS = "databricks"  # SQL warehouse + Unity Catalog volume


class ExtractorKind(StrEnum):
    FIXTURE = "fixture"  # offline: ground truth embedded in the sample receipts
    OPENAI = "openai"  # any OpenAI-compatible endpoint (OpenAI, Azure, Ollama, vLLM, ...)
    DATABRICKS = "databricks"  # Databricks Model Serving / Foundation Model APIs


class AsyncTrigger(StrEnum):
    THREAD = "thread"  # local: process in a background thread of the same process
    WORKER = "worker"  # leave it for `receipt-analyzer worker` or the Databricks file-arrival job
    JOB = "job"  # Databricks: call jobs.run_now on the processing job


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RA_", env_file=".env", extra="ignore", validate_by_name=True, validate_by_alias=True
    )

    backend: Backend = Backend.LOCAL
    data_dir: Path = Path("data")
    duckdb_path: Path | None = None
    policies_file: Path = Path("config/policies.yaml")
    actions_file: Path = Path("config/actions.yaml")

    extractor: ExtractorKind = ExtractorKind.FIXTURE
    openai_base_url: str | None = None
    openai_api_key: SecretStr | None = Field(default=None, validation_alias="OPENAI_API_KEY")
    model: str = "gpt-4.1-mini"
    llm_timeout_seconds: float = 90.0
    max_pages: int = 3

    async_trigger: AsyncTrigger = AsyncTrigger.THREAD
    processing_job_id: int | None = None
    lease_seconds: int = 300

    # Databricks backend
    catalog: str = "workspace"
    schema_name: str = Field(default="receipts", validation_alias="RA_SCHEMA")
    landing_volume: str = "landing"
    warehouse_id: str | None = Field(default=None, validation_alias="DATABRICKS_WAREHOUSE_ID")
    serving_endpoint: str = "databricks-claude-sonnet-4-5"

    @property
    def db_path(self) -> Path:
        return self.duckdb_path or self.data_dir / "receipts.duckdb"

    @property
    def landing_dir(self) -> Path:
        return self.data_dir / "landing"

    @property
    def volume_path(self) -> str:
        return f"/Volumes/{self.catalog}/{self.schema_name}/{self.landing_volume}"

    @property
    def llm_model(self) -> str:
        return self.serving_endpoint if self.extractor is ExtractorKind.DATABRICKS else self.model


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
