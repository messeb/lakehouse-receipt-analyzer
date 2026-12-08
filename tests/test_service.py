from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from receipt_analyzer.extraction.base import UnsupportedDocumentError
from receipt_analyzer.models import ProcessingMode, ReceiptStatus
from receipt_analyzer.runtime import build_service
from receipt_analyzer.samples import load_manifest
from receipt_analyzer.service import ReceiptService
from receipt_analyzer.status import ConcurrentUpdateError, InvalidTransitionError
from tests.conftest import make_settings


def submit(service: ReceiptService, samples_dir: Path, name: str, policy: str | None = None, **kw: object):  # type: ignore[no-untyped-def]
    path = samples_dir / name
    return service.submit(path.read_bytes(), path.name, policy_id=policy, submitted_by="tester", **kw)  # type: ignore[arg-type]


def test_all_samples_reach_expected_status(service: ReceiptService, samples_dir: Path) -> None:
    for entry in load_manifest(samples_dir):
        result = submit(service, samples_dir, entry["file"], entry["policy_id"])
        assert result.status.value == entry["expected_status"], entry["file"]
        assert result.decision is not None


def test_sync_submission_persists_everything(service: ReceiptService, samples_dir: Path) -> None:
    result = submit(service, samples_dir, "hotel-business-trip-ok.png", "business-trip-hotel")
    view = service.get(result.receipt_id)
    assert view is not None
    assert view.status is ReceiptStatus.AUTO_VALIDATED
    assert view.version == 2
    assert [e["to_status"] for e in view.events] == ["in_progress", "auto_validated"]
    assert view.extraction is not None and view.extraction.nights == 2
    assert view.decision is not None and view.decision["eligible_amount"] == 301.0
    assert service.file_bytes(result.receipt_id) == (samples_dir / "hotel-business-trip-ok.png").read_bytes()


def test_async_with_worker(service: ReceiptService, samples_dir: Path) -> None:
    result = submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries", mode=ProcessingMode.ASYNC)
    assert result.status is ReceiptStatus.IN_PROGRESS
    assert result.decision is None
    assert service.status(result.receipt_id) is ReceiptStatus.IN_PROGRESS
    assert service.process_pending() == [(result.receipt_id, "auto_validated")]
    assert service.process_pending() == []  # nothing left
    assert service.status(result.receipt_id) is ReceiptStatus.AUTO_VALIDATED


def test_async_with_background_thread(tmp_path: Path, samples_dir: Path) -> None:
    svc = build_service(make_settings(tmp_path))
    svc.executor = ThreadPoolExecutor(max_workers=1)
    result = submit(svc, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries", mode=ProcessingMode.ASYNC)
    deadline = time.time() + 10
    while svc.status(result.receipt_id) is ReceiptStatus.IN_PROGRESS and time.time() < deadline:
        time.sleep(0.05)
    assert svc.status(result.receipt_id) is ReceiptStatus.AUTO_VALIDATED


def test_lease_prevents_double_processing(service: ReceiptService, samples_dir: Path) -> None:
    result = submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries", mode=ProcessingMode.ASYNC)
    assert service.repo.acquire_lease(result.receipt_id, "other-worker", 300)
    assert service.process(result.receipt_id) is None  # leased by someone else
    assert service.status(result.receipt_id) is ReceiptStatus.IN_PROGRESS


def test_stuck_receipts_go_to_manual(service: ReceiptService, samples_dir: Path) -> None:
    result = submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries", mode=ProcessingMode.ASYNC)
    service.repo.engine.execute(
        "UPDATE ops_receipt_state SET attempts = 5 WHERE receipt_id = :id", {"id": result.receipt_id}
    )
    assert service.process_pending(max_attempts=5) == [(result.receipt_id, "manual_validation_needed")]


def test_extractor_crash_routes_to_manual(service: ReceiptService, samples_dir: Path) -> None:
    class Boom:
        name = "boom"

        def extract(self, document: object) -> object:
            raise RuntimeError("model down")

    service.extractor = Boom()  # type: ignore[assignment]
    result = submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries")
    assert result.status is ReceiptStatus.MANUAL_VALIDATION_NEEDED
    view = service.get(result.receipt_id)
    assert view is not None and "model down" in view.extraction_meta["error"]


def test_manual_review_flow(service: ReceiptService, samples_dir: Path) -> None:
    result = submit(service, samples_dir, "hotel-over-nightly-cap.pdf", "business-trip-hotel")
    assert result.status is ReceiptStatus.MANUAL_VALIDATION_NEEDED
    with pytest.raises(ValueError, match="reviewer"):
        service.review(result.receipt_id, reviewer=" ", approve=True)
    assert service.review(result.receipt_id, reviewer="finance", approve=True, eligible_amount=627.0) is (
        ReceiptStatus.MANUAL_VALIDATED
    )
    view = service.get(result.receipt_id)
    assert view is not None
    assert view.decision is not None and view.decision["source"] == "manual"
    assert view.decision["eligible_amount"] == 627.0
    with pytest.raises(InvalidTransitionError):  # terminal
        service.review(result.receipt_id, reviewer="finance", approve=False)


def test_manual_reject(service: ReceiptService, samples_dir: Path) -> None:
    result = submit(service, samples_dir, "hotel-missing-dates.png", "business-trip-hotel")
    assert service.review(result.receipt_id, reviewer="finance", approve=False, comment="no stay") is (
        ReceiptStatus.MANUAL_REJECTED
    )


def test_review_requires_manual_state(service: ReceiptService, samples_dir: Path) -> None:
    result = submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries")
    with pytest.raises(InvalidTransitionError):
        service.review(result.receipt_id, reviewer="finance", approve=True)


def test_appeal_and_reprocess(service: ReceiptService, samples_dir: Path) -> None:
    result = submit(service, samples_dir, "grocery-outside-range.png", "team-offsite-groceries")
    assert result.status is ReceiptStatus.AUTO_REJECTED
    assert service.appeal(result.receipt_id, actor="tester") is ReceiptStatus.MANUAL_VALIDATION_NEEDED
    assert service.reprocess(result.receipt_id, actor="tester") is ReceiptStatus.AUTO_REJECTED  # same data, same rules
    view = service.get(result.receipt_id)
    assert view is not None
    assert [e["to_status"] for e in view.events] == [
        "in_progress",
        "auto_rejected",
        "manual_validation_needed",
        "in_progress",
        "auto_rejected",
    ]


def test_duplicate_file_is_rejected(service: ReceiptService, samples_dir: Path) -> None:
    first = submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries")
    second = submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries")
    assert first.status is ReceiptStatus.AUTO_VALIDATED
    assert second.status is ReceiptStatus.AUTO_REJECTED
    assert second.decision is not None
    assert "DUPLICATE_FILE" in {f.code for f in second.decision.findings}


def test_optimistic_locking(service: ReceiptService, samples_dir: Path) -> None:
    result = submit(service, samples_dir, "hotel-missing-dates.png", "business-trip-hotel")
    with pytest.raises(ConcurrentUpdateError):
        service.repo.transition(result.receipt_id, ReceiptStatus.MANUAL_VALIDATED, "x", expected_version=1)


def test_rejects_unsupported_files_and_policies(service: ReceiptService) -> None:
    with pytest.raises(UnsupportedDocumentError):
        service.submit(b"hello", "notes.txt")
    with pytest.raises(UnsupportedDocumentError):
        service.submit(b"", "empty.png")
    with pytest.raises(KeyError):
        service.submit(b"\x89PNG", "x.png", policy_id="unknown-policy")


def test_unknown_image_goes_to_manual(service: ReceiptService) -> None:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (50, 50), "white").save(buf, format="JPEG")
    result = service.submit(buf.getvalue(), "photo.jpg", "image/jpeg", policy_id="business-trip-hotel")
    assert result.status is ReceiptStatus.MANUAL_VALIDATION_NEEDED  # fixture extractor: NOT_PARSABLE


def test_list_and_counts(service: ReceiptService, samples_dir: Path) -> None:
    submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries")
    submit(service, samples_dir, "not-a-receipt-brochure.png")
    rows = service.repo.list_receipts()
    assert len(rows) == 2
    assert service.repo.status_counts() == {"auto_validated": 1, "auto_rejected": 1}
    assert len(service.repo.list_receipts(status=ReceiptStatus.AUTO_REJECTED)) == 1
    assert len(service.repo.user_activities()) == 4
