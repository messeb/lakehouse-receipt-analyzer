from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from receipt_analyzer import cli, runtime
from receipt_analyzer.settings import get_settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("RA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("RA_EXTRACTOR", "fixture")
    monkeypatch.setenv("RA_ASYNC_TRIGGER", "worker")
    get_settings.cache_clear()
    runtime.default_service.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def run(*args: str) -> str:
    result = CliRunner().invoke(cli.app, list(args))
    assert result.exit_code == 0, result.output
    return result.output


def test_demo_end_to_end(env: Path) -> None:
    out = run("demo", "--samples-dir", str(env / "samples"))
    assert out.count("✓") == 10 and "✗" not in out
    assert "all checks passed" in out
    assert (env / "data/outbox/payout.jsonl").read_text().count("\n") == 4
    assert "auto_validated" in run("list")
    run("pipeline")
    assert "ok" in run("quality")


def test_submit_status_review(env: Path) -> None:
    run("samples", "--out", str(env / "s"))
    out = run("submit", str(env / "s/hotel-missing-dates.png"), "--policy", "business-trip-hotel", "--user", "jana")
    receipt_id = json.loads(out)["receipt_id"]
    assert json.loads(out)["status"] == "manual_validation_needed"
    assert (
        run("review", receipt_id, "--reviewer", "finance", "--approve", "--amount", "137").strip() == "manual_validated"
    )
    assert json.loads(run("status", receipt_id))["status"] == "manual_validated"
    assert "payout" in run("dispatch", "--actions-file", "config/actions.demo.yaml")


def test_async_and_worker(env: Path) -> None:
    run("samples", "--out", str(env / "s"))
    out = json.loads(run("submit", str(env / "s/grocery-offsite-ok.png"), "--async"))
    assert out["status"] == "in_progress"
    assert "auto_validated" in run("worker")


def test_policies_and_benchmark(env: Path) -> None:
    assert "business-trip-hotel" in run("policies")
    run("samples", "--out", str(env / "s"))
    summary = json.loads(run("benchmark", "--samples-dir", str(env / "s")))
    assert summary["status_accuracy"] == 1.0 and summary["samples"] == 10
