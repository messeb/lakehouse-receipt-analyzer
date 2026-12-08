from pathlib import Path

from receipt_analyzer.pipeline import LAYERS, build_layers
from receipt_analyzer.quality import failed_errors, run_checks
from receipt_analyzer.samples import load_manifest
from receipt_analyzer.service import ReceiptService


def load_all(service: ReceiptService, samples_dir: Path) -> None:
    for e in load_manifest(samples_dir):
        p = samples_dir / e["file"]
        service.submit(p.read_bytes(), p.name, policy_id=e["policy_id"], submitted_by="t")


def test_medallion_build(service: ReceiptService, samples_dir: Path, tmp_path: Path) -> None:
    load_all(service, samples_dir)
    results = {r.table: r.rows for r in build_layers(service.repo.engine, export_parquet_dir=tmp_path / "pq")}
    assert set(results) == {t for ts in LAYERS.values() for t in ts}
    assert results["silver_receipts"] == 10
    assert results["gold_receipts"] == 10
    assert results["silver_receipt_items"] == 36  # brochure has no items
    assert (tmp_path / "pq/gold/gold_receipts.parquet").exists()

    q = service.repo.engine.query
    kpi = q("SELECT * FROM gold_daily_kpis")[0]
    assert kpi["receipts"] == 10
    assert kpi["auto_validated"] == 4 and kpi["auto_rejected"] == 2 and kpi["manual_validation_needed"] == 4
    assert float(kpi["automation_rate"]) == 0.6
    assert float(kpi["payable_amount"]) == 366.25
    hotel = q("SELECT * FROM gold_receipts WHERE retailer_name = 'Hotel Rheinblick' AND nights = 2")[0]
    assert hotel["is_payable"] and float(hotel["payable_amount"]) == 301.0
    assert len(q("SELECT * FROM gold_review_queue")) == 4
    codes = {r["code"] for r in q("SELECT code FROM gold_finding_counts")}
    assert {"OUTSIDE_TIME_RANGE", "NOT_A_RECEIPT", "OVER_NIGHTLY_CAP", "LOW_CONFIDENCE"} <= codes


def test_quality_checks(service: ReceiptService, samples_dir: Path) -> None:
    results = run_checks(service.repo.engine)  # before the pipeline: gold checks are skipped
    assert not failed_errors(results)
    load_all(service, samples_dir)
    build_layers(service.repo.engine)
    results = run_checks(service.repo.engine)
    assert all(r.ok for r in results), [r for r in results if not r.ok]
    rows = service.repo.engine.query("SELECT count(DISTINCT run_id) AS n FROM ops_data_quality_results")
    assert rows[0]["n"] == 2


def test_quality_detects_broken_state(service: ReceiptService, samples_dir: Path) -> None:
    load_all(service, samples_dir)
    service.repo.engine.execute("UPDATE ops_receipt_state SET version = 99")
    failed = {r.name for r in failed_errors(run_checks(service.repo.engine, persist=False))}
    assert "status_version_matches_event_log" in failed
