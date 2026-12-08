"""Application service: the use cases behind the Streamlit app, the API, the CLI and the jobs.

```
submit ──► bronze upload + status in_progress ──► sync: process() now, return the decision
                                               └► async: background thread / worker / Databricks job
process ──► extractor (LLM) ──► lexicon enrich ──► rules ──► decision ──► status transition
review  ──► manual_validation_needed ──► manual_validated | manual_rejected
```
"""

from __future__ import annotations

import hashlib
import logging
import os
import socket
from concurrent.futures import Executor
from dataclasses import dataclass
from datetime import UTC

from .categorize import enrich
from .extraction.base import Document, Extractor
from .models import (
    Decision,
    DecisionOutcome,
    ExtractionResult,
    ExtractionRun,
    Finding,
    ProcessingMode,
    ReceiptExtraction,
    ReceiptStatus,
    ReceiptView,
    Severity,
)
from .policies import PolicyBook
from .rules import DecisionContext, decide
from .status import ConcurrentUpdateError, InvalidTransitionError
from .storage.blobs import BlobStore
from .storage.repository import Repository, new_id, utcnow

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SubmissionResult:
    receipt_id: str
    status: ReceiptStatus
    decision: Decision | None = None

    @property
    def is_final_for_now(self) -> bool:
        return self.status is not ReceiptStatus.IN_PROGRESS


class ReceiptService:
    def __init__(
        self,
        repo: Repository,
        blobs: BlobStore,
        extractor: Extractor,
        policies: PolicyBook,
        *,
        executor: Executor | None = None,
        lease_seconds: int = 300,
        max_pages: int = 3,
        async_hook: object | None = None,
    ) -> None:
        self.repo = repo
        self.blobs = blobs
        self.extractor = extractor
        self.policies = policies
        self.executor = executor
        self.lease_seconds = lease_seconds
        self.max_pages = max_pages
        # optional callable(receipt_id) used in async mode instead of the executor (e.g. Databricks jobs.run_now)
        self.async_hook = async_hook
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}"

    # ------------------------------------------------------------------ submit

    def submit(
        self,
        content: bytes,
        filename: str,
        content_type: str | None = None,
        *,
        submitted_by: str | None = None,
        policy_id: str | None = None,
        mode: ProcessingMode = ProcessingMode.SYNC,
        source: str = "api",
    ) -> SubmissionResult:
        document = Document.from_upload(content, filename, content_type)  # validates type and size
        if policy_id is not None:
            self.policies.get(policy_id)  # fail fast on unknown policies
        receipt_id = new_id()
        uri = self.blobs.put(receipt_id, filename, content)
        self.repo.insert_upload(
            receipt_id=receipt_id,
            file_uri=uri,
            file_name=filename,
            content_type=document.content_type,
            file_sha256=hashlib.sha256(content).hexdigest(),
            file_size_bytes=len(content),
            submitted_by=submitted_by,
            policy_id=policy_id,
            processing_mode=mode,
            source=source,
            uploaded_at=utcnow(),
        )
        self.repo.create_state(receipt_id, actor=f"user:{submitted_by}" if submitted_by else "system:upload")
        log.info("receipt %s uploaded (%s, %s)", receipt_id, mode.value, policy_id or "auto")

        if mode is ProcessingMode.SYNC:
            decision = self.process(receipt_id, document=document)
            status = decision.outcome.status if decision else self.status(receipt_id)
            return SubmissionResult(receipt_id, status, decision)

        if callable(self.async_hook):
            self.async_hook(receipt_id)
        elif self.executor is not None:
            self.executor.submit(self._process_safely, receipt_id)
        return SubmissionResult(receipt_id, ReceiptStatus.IN_PROGRESS)

    # ------------------------------------------------------------------ process

    def _process_safely(self, receipt_id: str) -> None:
        try:
            self.process(receipt_id)
        except Exception:  # pragma: no cover - logged; the lease expires and the worker retries
            log.exception("processing %s failed", receipt_id)

    def process(self, receipt_id: str, document: Document | None = None) -> Decision | None:
        """Extract, classify and move the receipt out of `in_progress`. Idempotent per lease.

        Returns None if another worker holds the lease or the receipt is no longer in progress.
        """
        if not self.repo.acquire_lease(receipt_id, self.worker_id, self.lease_seconds):
            log.info("receipt %s is not processable (leased or not in progress)", receipt_id)
            return None
        upload = self.repo.get_upload(receipt_id)
        if upload is None:
            raise KeyError(receipt_id)
        if document is None:
            document = Document(
                content=self.blobs.get(upload["file_uri"]),
                filename=upload["file_name"],
                content_type=upload["content_type"],
            )

        try:
            run = self.extractor.extract(document)
        except Exception as exc:  # extractors catch their own errors; this is the last line of defence
            log.exception("extractor %s failed for %s", self.extractor.name, receipt_id)
            run = ExtractionRun(
                extraction=ReceiptExtraction.empty(ExtractionResult.UNKNOWN_ERROR, notes="extractor crashed"),
                extractor=self.extractor.name,
                error=f"{type(exc).__name__}: {exc}"[:2000],
            )
        run = run.model_copy(update={"extraction": enrich(run.extraction)})
        extraction_id = self.repo.insert_extraction(receipt_id, run)

        ex = run.extraction
        ctx = DecisionContext(
            submitted_on=upload["uploaded_at"].astimezone(UTC).date(),
            duplicate_file_of=self.repo.duplicate_file_of(upload["file_sha256"], receipt_id),
            possible_duplicates=self.repo.possible_duplicates(ex, receipt_id)
            if ex.result is ExtractionResult.SUCCESS
            else (),
        )
        decision = decide(receipt_id, ex, self.policies, ctx, policy_id=upload["policy_id"])
        if run.error:
            decision.findings.append(Finding(code="EXTRACTOR_ERROR", severity=Severity.INFO, message=run.error[:300]))
        self.repo.insert_rules_decision(decision, extraction_id)
        comment = "; ".join(f.code for f in decision.findings if f.severity is not Severity.INFO) or "all checks passed"
        try:
            self.repo.transition(receipt_id, decision.outcome.status, actor="system:rules", comment=comment)
        except (ConcurrentUpdateError, InvalidTransitionError):
            log.warning("receipt %s changed while it was processed; decision kept, status untouched", receipt_id)
        log.info("receipt %s -> %s (%s)", receipt_id, decision.outcome.value, comment)
        return decision

    def process_pending(self, limit: int = 50, max_attempts: int = 5) -> list[tuple[str, str]]:
        """Worker loop body: process all claimable `in_progress` receipts.

        Receipts that failed `max_attempts` times (crashes, timeouts) are handed to a human
        instead of being retried forever.
        """
        results = []
        for receipt_id in self.repo.stuck_receipt_ids(max_attempts=max_attempts):
            try:
                self.repo.transition(
                    receipt_id,
                    ReceiptStatus.MANUAL_VALIDATION_NEEDED,
                    actor="system:worker",
                    comment=f"PROCESSING_FAILED after {max_attempts} attempts",
                )
                results.append((receipt_id, ReceiptStatus.MANUAL_VALIDATION_NEEDED.value))
            except (ConcurrentUpdateError, InvalidTransitionError):
                continue
        for receipt_id in self.repo.pending_receipt_ids(limit=limit, max_attempts=max_attempts):
            decision = self.process(receipt_id)
            if decision is not None:
                results.append((receipt_id, decision.outcome.value))
        return results

    # ------------------------------------------------------------------ manual workflow

    def review(
        self,
        receipt_id: str,
        *,
        reviewer: str,
        approve: bool,
        eligible_amount: float | None = None,
        comment: str | None = None,
    ) -> ReceiptStatus:
        """Close a manual validation: `manual_validated` (optionally with a corrected amount) or `manual_rejected`."""
        if not reviewer.strip():
            raise ValueError("reviewer is required")
        state = self.repo.get_state(receipt_id)
        if state is None:
            raise KeyError(receipt_id)
        target = ReceiptStatus.MANUAL_VALIDATED if approve else ReceiptStatus.MANUAL_REJECTED
        previous = self.repo.latest_decision(receipt_id) or {}
        amount = 0.0
        if approve:
            amount = eligible_amount if eligible_amount is not None else float(previous.get("eligible_amount") or 0.0)
            if amount <= 0:
                raise ValueError("an approved receipt needs an eligible amount > 0")
        # status first (validates the transition and the version), then the decision record
        self.repo.transition(
            receipt_id, target, actor=f"user:{reviewer}", comment=comment, expected_version=int(state["version"])
        )
        self.repo.insert_decision(
            receipt_id=receipt_id,
            extraction_id=None,
            source="manual",
            policy_id=previous.get("policy_id"),
            outcome=target.value,
            claimed_amount=previous.get("claimed_amount"),
            eligible_amount=amount,
            currency=previous.get("currency"),
            findings=[{"code": "MANUAL_REVIEW", "severity": "info", "message": comment or ""}],
            evaluations=None,
            rules_version=None,
            decided_by=f"user:{reviewer}",
        )
        return target

    def appeal(self, receipt_id: str, *, actor: str, comment: str | None = None) -> ReceiptStatus:
        """`auto_rejected` → `manual_validation_needed`: a human takes a second look."""
        self.repo.transition(receipt_id, ReceiptStatus.MANUAL_VALIDATION_NEEDED, actor=f"user:{actor}", comment=comment)
        return ReceiptStatus.MANUAL_VALIDATION_NEEDED

    def reprocess(self, receipt_id: str, *, actor: str, mode: ProcessingMode = ProcessingMode.SYNC) -> ReceiptStatus:
        """`manual_validation_needed` → `in_progress` → run the model again (e.g. after a prompt fix)."""
        self.repo.transition(receipt_id, ReceiptStatus.IN_PROGRESS, actor=f"user:{actor}", comment="reprocess")
        if mode is ProcessingMode.SYNC:
            self.process(receipt_id)
        elif self.executor is not None:
            self.executor.submit(self._process_safely, receipt_id)
        return self.status(receipt_id)

    # ------------------------------------------------------------------ reads

    def status(self, receipt_id: str) -> ReceiptStatus:
        state = self.repo.get_state(receipt_id)
        if state is None:
            raise KeyError(receipt_id)
        return ReceiptStatus(state["status"])

    def get(self, receipt_id: str) -> ReceiptView | None:
        return self.repo.get_view(receipt_id)

    def file_bytes(self, receipt_id: str) -> bytes:
        upload = self.repo.get_upload(receipt_id)
        if upload is None:
            raise KeyError(receipt_id)
        return self.blobs.get(upload["file_uri"])


def outcome_label(outcome: DecisionOutcome | ReceiptStatus | str) -> str:
    return str(getattr(outcome, "value", outcome)).replace("_", " ")
