"""Wire the components for a backend: local (DuckDB + folder) or Databricks (warehouse/Spark + volume)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from typing import Any

from .extraction.base import Extractor, build_extractor
from .policies import PolicyBook, load_policies
from .service import ReceiptService
from .settings import AsyncTrigger, Backend, Settings, get_settings
from .storage.blobs import BlobStore, LocalBlobStore, VolumeBlobStore
from .storage.engines import DatabricksSqlEngine, DuckDBEngine, SparkEngine, SqlEngine
from .storage.repository import Repository

_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="receipt-worker")


def build_engine(settings: Settings) -> SqlEngine:
    if settings.backend is Backend.LOCAL:
        return DuckDBEngine(settings.db_path)
    if not settings.warehouse_id:
        raise RuntimeError("DATABRICKS_WAREHOUSE_ID is required for RA_BACKEND=databricks")
    return DatabricksSqlEngine(settings.warehouse_id, settings.catalog, settings.schema_name)


def build_blobs(settings: Settings) -> BlobStore:
    if settings.backend is Backend.LOCAL:
        return LocalBlobStore(settings.landing_dir)
    return VolumeBlobStore(settings.volume_path)


def _job_hook(settings: Settings) -> Any:
    from databricks.sdk import WorkspaceClient

    if settings.processing_job_id is None:
        raise RuntimeError("RA_PROCESSING_JOB_ID is required for RA_ASYNC_TRIGGER=job")
    client = WorkspaceClient()
    job_id = settings.processing_job_id

    def hook(receipt_id: str) -> None:
        client.jobs.run_now(job_id=job_id, job_parameters={"receipt_id": receipt_id})

    return hook


def build_service(
    settings: Settings | None = None,
    *,
    engine: SqlEngine | None = None,
    blobs: BlobStore | None = None,
    extractor: Extractor | None = None,
    policies: PolicyBook | None = None,
    init_schema: bool = True,
) -> ReceiptService:
    settings = settings or get_settings()
    repo = Repository(engine or build_engine(settings))
    if init_schema:
        repo.init_schema()
    executor = _EXECUTOR if settings.async_trigger is AsyncTrigger.THREAD else None
    hook = _job_hook(settings) if settings.async_trigger is AsyncTrigger.JOB else None
    return ReceiptService(
        repo,
        blobs or build_blobs(settings),
        extractor or build_extractor(settings),
        policies or load_policies(settings.policies_file),
        executor=executor,
        lease_seconds=settings.lease_seconds,
        max_pages=settings.max_pages,
        async_hook=hook,
    )


def build_spark_service(spark: Any, settings: Settings) -> ReceiptService:
    """Inside a Databricks job: Spark for SQL and the volume's FUSE path for files."""
    engine = SparkEngine(spark, settings.catalog, settings.schema_name)
    settings = settings.model_copy(update={"async_trigger": AsyncTrigger.WORKER})
    return build_service(settings, engine=engine, blobs=LocalBlobStore(settings.volume_path))


@lru_cache(maxsize=1)
def default_service() -> ReceiptService:
    """Process-wide singleton for the Streamlit app and the API."""
    return build_service()
