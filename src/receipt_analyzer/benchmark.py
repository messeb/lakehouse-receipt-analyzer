"""Benchmark an extractor (LLM or other) against labelled samples.

The ground truth comes from the sample files themselves (see `samples.py`); for real
receipts, put your own files with a `<file>.json` ground truth next to them in a folder
with a manifest. The status comparison runs the same rules on the extracted data and on the
ground truth, so it measures what matters: does the model lead to the same decision?
"""

from __future__ import annotations

import statistics
from datetime import date
from pathlib import Path
from typing import Any

from .categorize import enrich
from .extraction.base import Document, build_extractor
from .extraction.fixture import read_ground_truth
from .models import ReceiptExtraction
from .policies import load_policies
from .rules import DecisionContext, decide
from .samples import load_manifest
from .settings import get_settings

FIELDS = ("result", "receipt_type", "purchase_date", "stay_start", "stay_end", "currency", "total_amount", "retailer")


def _field_equal(name: str, got: ReceiptExtraction, truth: ReceiptExtraction) -> bool:
    if name == "total_amount":
        if got.total_amount is None or truth.total_amount is None:
            return got.total_amount == truth.total_amount
        return abs(got.total_amount - truth.total_amount) <= 0.01
    if name == "retailer":
        g = (got.retailer.name if got.retailer else "") or ""
        t = (truth.retailer.name if truth.retailer else "") or ""
        return g.strip().lower() == t.strip().lower()
    return bool(getattr(got, name) == getattr(truth, name))


def _ground_truth(path: Path, document: Document) -> ReceiptExtraction:
    sidecar = path.with_suffix(path.suffix + ".json")
    raw = sidecar.read_text(encoding="utf-8") if sidecar.exists() else read_ground_truth(document)
    if raw is None:
        raise FileNotFoundError(f"no ground truth for {path}")
    return ReceiptExtraction.model_validate_json(raw)


def run_benchmark(samples_dir: str | Path, submitted_on: date | None = None) -> dict[str, Any]:
    settings = get_settings()
    extractor = build_extractor(settings)
    book = load_policies(settings.policies_file)
    ctx = DecisionContext(submitted_on=submitted_on or date.today())
    rows: list[dict[str, Any]] = []
    for entry in load_manifest(samples_dir):
        path = Path(samples_dir) / entry["file"]
        document = Document.from_upload(path.read_bytes(), path.name)
        truth = enrich(_ground_truth(path, document))
        run = extractor.extract(document)
        got = enrich(run.extraction)
        expected = decide("truth", truth, book, ctx, entry["policy_id"])
        actual = decide("actual", got, book, ctx, entry["policy_id"])
        categories_ok = (
            sum(a.category == b.category for a, b in zip(got.items, truth.items, strict=False))
            if len(got.items) == len(truth.items)
            else 0
        )
        rows.append(
            {
                "file": entry["file"],
                "fields": {f: _field_equal(f, got, truth) for f in FIELDS},
                "items_count_ok": len(got.items) == len(truth.items),
                "item_categories_ok": categories_ok,
                "items": len(truth.items),
                "status_expected": expected.outcome.value,
                "status_actual": actual.outcome.value,
                "status_ok": expected.outcome == actual.outcome,
                "eligible_expected": expected.eligible_amount,
                "eligible_actual": actual.eligible_amount,
                "input_tokens": run.input_tokens or 0,
                "output_tokens": run.output_tokens or 0,
                "latency_ms": run.latency_ms or 0,
                "error": run.error,
            }
        )
    n = len(rows) or 1
    latencies = sorted(r["latency_ms"] for r in rows) or [0]
    items_total = sum(r["items"] for r in rows) or 1
    summary = {
        "extractor": extractor.name,
        "model": getattr(extractor, "model", None),
        "samples": len(rows),
        "status_accuracy": round(sum(r["status_ok"] for r in rows) / n, 3),
        "field_accuracy": {f: round(sum(r["fields"][f] for r in rows) / n, 3) for f in FIELDS},
        "item_count_accuracy": round(sum(r["items_count_ok"] for r in rows) / n, 3),
        "item_category_accuracy": round(sum(r["item_categories_ok"] for r in rows) / items_total, 3),
        "eligible_amount_exact": round(
            sum(abs(r["eligible_expected"] - r["eligible_actual"]) < 0.01 for r in rows) / n, 3
        ),
        "input_tokens": sum(r["input_tokens"] for r in rows),
        "output_tokens": sum(r["output_tokens"] for r in rows),
        "latency_ms_mean": round(statistics.fmean(latencies)),
        "latency_ms_p95": latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))],
        "errors": sum(1 for r in rows if r["error"]),
    }
    return {"summary": summary, "results": rows}
