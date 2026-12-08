"""The Databricks code path on local Spark + Delta: `SparkEngine`, Delta DML and the same SQL files.

Run with `make test-spark` (needs the `spark` dependency group and Java 17+). Skipped otherwise.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from receipt_analyzer.actions import ActionConfig, ActionDispatcher
from receipt_analyzer.models import ReceiptStatus
from receipt_analyzer.pipeline import build_layers
from receipt_analyzer.quality import run_checks
from receipt_analyzer.runtime import build_service
from receipt_analyzer.samples import load_manifest
from receipt_analyzer.service import ReceiptService
from receipt_analyzer.status import ConcurrentUpdateError
from receipt_analyzer.storage.blobs import LocalBlobStore
from receipt_analyzer.storage.engines import SparkEngine
from tests.conftest import make_settings

pytestmark = pytest.mark.spark

pytest.importorskip("pyspark")
pytest.importorskip("delta")
if shutil.which("java") is None:  # pragma: no cover
    pytest.skip("Java is not installed", allow_module_level=True)


@pytest.fixture(scope="module")
def spark(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
    from delta import configure_spark_with_delta_pip
    from pyspark.sql import SparkSession

    warehouse = tmp_path_factory.mktemp("spark-warehouse")
    builder = (
        SparkSession.builder.master("local[2]")
        .appName("receipt-analyzer-tests")
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
        .config("spark.sql.sources.default", "delta")  # like Databricks: tables are Delta by default
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.sql.warehouse.dir", str(warehouse))
        .config("spark.ui.enabled", "false")
    )
    session = configure_spark_with_delta_pip(builder).getOrCreate()
    session.sparkContext.setLogLevel("ERROR")
    yield session
    session.stop()


@pytest.fixture(scope="module")
def service(spark: Any, tmp_path_factory: pytest.TempPathFactory) -> ReceiptService:
    tmp = tmp_path_factory.mktemp("spark-data")
    engine = SparkEngine(spark, "spark_catalog", "receipts_test", inline_params=True)
    return build_service(make_settings(tmp), engine=engine, blobs=LocalBlobStore(tmp / "volume"))


def test_samples_classify_and_layers_build(service: ReceiptService, samples_dir: Path) -> None:
    for entry in load_manifest(samples_dir):
        path = samples_dir / entry["file"]
        result = service.submit(path.read_bytes(), path.name, policy_id=entry["policy_id"], submitted_by="spark")
        assert result.status.value == entry["expected_status"], entry["file"]

    results = {r.table: r.rows for r in build_layers(service.repo.engine)}
    assert results["silver_receipts"] == 10
    assert results["silver_receipt_items"] == 36
    kpi = service.repo.engine.query("SELECT * FROM gold_daily_kpis")[0]
    assert kpi["receipts"] == 10
    assert float(kpi["automation_rate"]) == 0.6
    assert float(kpi["payable_amount"]) == 366.25
    assert all(r.ok for r in run_checks(service.repo.engine)), "data quality checks failed on Spark"


def test_review_locking_and_actions(service: ReceiptService, tmp_path: Path) -> None:
    # runs after the test above (same module-scoped service): take a receipt from the review queue
    queued = service.repo.list_receipts(status=ReceiptStatus.MANUAL_VALIDATION_NEEDED)
    assert len(queued) == 4
    rid = queued[0]["receipt_id"]

    # compare-and-set: Delta UPDATE reports num_affected_rows, a stale version updates nothing
    state = service.repo.get_state(rid)
    assert state is not None
    with pytest.raises(ConcurrentUpdateError):
        service.repo.transition(
            rid, ReceiptStatus.MANUAL_VALIDATED, actor="x", expected_version=int(state["version"]) - 1
        )

    service.review(rid, approve=True, reviewer="beth", eligible_amount=120.0, comment="checked with the hotel")
    assert service.status(rid) is ReceiptStatus.MANUAL_VALIDATED

    outbox = tmp_path / "actions.jsonl"
    cfg = ActionConfig.model_validate(
        {
            "version": "1",
            "actions": [{"name": "payout-log", "kind": "log", "path": str(outbox), "on_status": ["manual_validated"]}],
        }
    )
    dispatcher = ActionDispatcher(service.repo, cfg)
    assert dict(dispatcher.run_once().counts) == {"payout-log:succeeded": 1}
    assert dispatcher.run_once().total == 0  # idempotent per (event, action)
    assert rid in outbox.read_text()
