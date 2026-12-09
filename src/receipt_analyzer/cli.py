"""`receipt-analyzer` command line: run the product locally or against Databricks."""

from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path
from typing import Annotated, Any

import typer

from .models import ProcessingMode, ReceiptStatus
from .settings import get_settings

app = typer.Typer(
    name="receipt-analyzer",
    help="Receipt validation data product: classify receipts and drive the payout workflow.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)


def _json(data: Any) -> None:
    typer.echo(json.dumps(data, indent=2, default=str, ensure_ascii=False))


def _service() -> Any:
    from .runtime import build_service

    return build_service()


@app.callback()
def main(verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Debug logging")] = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    for noisy in ("httpx", "openai", "urllib3", "databricks"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


@app.command()
def init() -> None:
    """Create the bronze and operational tables (idempotent)."""
    _service()
    typer.echo("tables ready")


@app.command()
def samples(out: Annotated[Path, typer.Option(help="Output folder")] = Path("samples/receipts")) -> None:
    """Write the synthetic sample receipts (with embedded ground truth) and their manifest."""
    from .samples import write_samples

    for path in write_samples(out):
        typer.echo(path)


@app.command()
def policies() -> None:
    """List the configured policies."""
    from .policies import load_policies

    book = load_policies(get_settings().policies_file)
    for p in book.policies:
        types = ",".join(t.value for t in p.receipt_types)
        dates = f"{p.valid_from or '…'} → {p.valid_to or '…'}" if p.check_dates else "any date"
        typer.echo(f"{p.id:26} {types:42} {dates:25} {p.name}")


@app.command()
def submit(
    file: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="Receipt image or PDF")],
    policy: Annotated[str | None, typer.Option(help="Policy id; default: auto-match")] = None,
    user: Annotated[str | None, typer.Option(help="Submitter")] = None,
    async_: Annotated[bool, typer.Option("--async", help="Return immediately; the worker processes it")] = False,
) -> None:
    """Upload one receipt and print the classification (or the receipt id in async mode)."""
    service = _service()
    mode = ProcessingMode.ASYNC if async_ else ProcessingMode.SYNC
    result = service.submit(file.read_bytes(), file.name, submitted_by=user, policy_id=policy, mode=mode, source="cli")
    _json(
        {
            "receipt_id": result.receipt_id,
            "status": result.status.value,
            "decision": result.decision.model_dump(mode="json", exclude={"evaluations"}) if result.decision else None,
        }
    )


@app.command()
def status(receipt_id: str) -> None:
    """Show a receipt: status, extraction, decision, history and action runs."""
    view = _service().get(receipt_id)
    if view is None:
        typer.echo(f"unknown receipt {receipt_id}", err=True)
        raise typer.Exit(1)
    _json(view.model_dump(mode="json"))


@app.command("list")
def list_(
    status: Annotated[ReceiptStatus | None, typer.Option(help="Filter by status")] = None,
    limit: int = 50,
) -> None:
    """List receipts, newest first."""
    for row in _service().repo.list_receipts(status=status, limit=limit):
        amount = "" if row["eligible_amount"] is None else f"{row['eligible_amount']:>9.2f} {row['currency'] or ''}"
        typer.echo(
            f"{row['receipt_id']}  {row['status']:26} {row['policy_id'] or '-':26} {amount:14} {row['file_name']}"
        )


@app.command()
def review(
    receipt_id: str,
    reviewer: Annotated[str, typer.Option(help="Who decides")],
    approve: Annotated[bool, typer.Option("--approve/--reject", help="Validate or reject")],
    amount: Annotated[float | None, typer.Option(help="Corrected eligible amount")] = None,
    comment: Annotated[str | None, typer.Option()] = None,
) -> None:
    """Close a manual validation (manual_validated / manual_rejected)."""
    result = _service().review(receipt_id, reviewer=reviewer, approve=approve, eligible_amount=amount, comment=comment)
    typer.echo(result.value)


@app.command()
def appeal(receipt_id: str, user: Annotated[str, typer.Option()], comment: str | None = None) -> None:
    """Send an auto_rejected receipt to manual validation."""
    typer.echo(_service().appeal(receipt_id, actor=user, comment=comment).value)


@app.command()
def reprocess(receipt_id: str, user: Annotated[str, typer.Option()]) -> None:
    """Run extraction and rules again for a receipt in manual validation."""
    typer.echo(_service().reprocess(receipt_id, actor=user).value)


@app.command()
def worker(
    loop: Annotated[bool, typer.Option(help="Keep polling")] = False,
    interval: Annotated[int, typer.Option(help="Seconds between polls")] = 5,
    limit: int = 50,
) -> None:
    """Process async uploads (in_progress receipts without an active lease)."""
    service = _service()
    while True:
        for receipt_id, outcome in service.process_pending(limit=limit):
            typer.echo(f"{receipt_id} -> {outcome}")
        if not loop:
            break
        time.sleep(interval)


@app.command()
def dispatch(
    loop: Annotated[bool, typer.Option(help="Keep running (cron-like)")] = False,
    interval: Annotated[int, typer.Option(help="Seconds between runs")] = 60,
    actions_file: Annotated[Path | None, typer.Option(help="Default: RA_ACTIONS_FILE")] = None,
    dry_run: Annotated[bool, typer.Option(help="Show what would be called")] = False,
) -> None:
    """Call the configured endpoints for status changes (payout, notifications)."""
    from .actions import ActionDispatcher, load_actions

    service = _service()
    config = load_actions(actions_file or get_settings().actions_file)
    dispatcher = ActionDispatcher(service.repo, config, dry_run=dry_run)
    while True:
        report = dispatcher.run_once()
        for item in report.details:
            typer.echo(f"{item['action']:20} {item['receipt_id']}  {item['result']}")
        if not loop:
            typer.echo(f"{report.total} action run(s)")
            break
        time.sleep(interval)


@app.command()
def pipeline(parquet_dir: Annotated[Path | None, typer.Option(help="Also export Parquet here")] = None) -> None:
    """Rebuild the silver and gold tables."""
    from .pipeline import build_layers

    for result in build_layers(_service().repo.engine, export_parquet_dir=parquet_dir):
        typer.echo(f"{result.table:28} {result.rows:>8} rows  {result.seconds:6.2f}s")


@app.command()
def quality() -> None:
    """Run the data quality checks; exit code 1 if an `error` check fails."""
    from .quality import failed_errors, run_checks

    results = run_checks(_service().repo.engine)
    for r in results:
        mark = "ok  " if r.ok else ("FAIL" if r.severity == "error" else "WARN")
        typer.echo(f"{mark} {r.name:38} {r.dimension:13} observed={r.observed}")
    if failed_errors(results):
        raise typer.Exit(1)


@app.command()
def demo(
    samples_dir: Annotated[Path, typer.Option()] = Path("samples/receipts"),
) -> None:
    """Offline end to end: samples → submit → pipeline → actions → quality. No API key needed."""
    import os

    from .actions import ActionDispatcher, load_actions
    from .pipeline import build_layers
    from .quality import run_checks
    from .samples import load_manifest, write_samples

    if not (samples_dir / "manifest.json").exists():
        write_samples(samples_dir)
    service = _service()
    typer.echo(f"extractor: {service.extractor.name}\n")
    for entry in load_manifest(samples_dir):
        path = samples_dir / entry["file"]
        result = service.submit(
            path.read_bytes(), path.name, policy_id=entry["policy_id"], submitted_by="demo", source="cli"
        )
        codes = ",".join(f.code for f in result.decision.findings) if result.decision else ""
        mark = "✓" if result.status.value == entry["expected_status"] else "✗"
        typer.echo(f"{mark} {path.name:36} {result.status.value:26} {codes}")
    typer.echo("")
    for t in build_layers(service.repo.engine):
        typer.echo(f"  built {t.table:26} {t.rows:>5} rows")
    os.environ.setdefault("RA_DATA_DIR", str(get_settings().data_dir))
    report = ActionDispatcher(service.repo, load_actions("config/actions.demo.yaml")).run_once()
    typer.echo(f"\nactions: {dict(report.counts)} (see {get_settings().data_dir}/outbox/)")
    failed = [r.name for r in run_checks(service.repo.engine) if not r.ok]
    typer.echo(f"quality: {failed or 'all checks passed'}")


@app.command()
def benchmark(
    samples_dir: Annotated[Path, typer.Option()] = Path("samples/receipts"),
    out: Annotated[Path | None, typer.Option(help="Write the per-file results as JSON")] = None,
) -> None:
    """Compare the configured extractor with the ground truth of the labelled samples.

    Reports field accuracy, status accuracy, tokens and latency. Run it once per model/provider
    (RA_EXTRACTOR, RA_MODEL, RA_SERVING_ENDPOINT) to choose one.
    """
    from .benchmark import run_benchmark

    report = run_benchmark(samples_dir)
    _json(report["summary"])
    if out:
        out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")


@app.command("train-categorizer")
def train_categorizer(
    data: Annotated[Path, typer.Option(help="CSV with description,category")] = Path("samples/item_categories.csv"),
) -> None:
    """Cross-validate a TF-IDF + logistic regression item categorizer against the keyword lexicon."""
    from .ml import compare_categorizers

    _json(compare_categorizers(data))


@app.command("serve-api")
def serve_api(host: str = "127.0.0.1", port: int = 8000, reload: bool = False) -> None:
    """Start the REST API (needs the `api` extra)."""
    import uvicorn

    uvicorn.run("receipt_analyzer.api:app", host=host, port=port, reload=reload)


if __name__ == "__main__":  # pragma: no cover
    app()
