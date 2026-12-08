"""All reads and writes of the operational and bronze tables.

Statements are Databricks SQL with named parameters and run unchanged on DuckDB (transpiled),
a SQL warehouse and Spark. Status changes use compare-and-set on `ops_receipt_state.version`
so the Streamlit app, the API, the worker and the dispatcher can run concurrently.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from importlib import resources
from typing import Any

from ..models import (
    Decision,
    ExtractionRun,
    ProcessingMode,
    ReceiptExtraction,
    ReceiptStatus,
    ReceiptView,
)
from ..sql_compat import split_statements
from ..status import ConcurrentUpdateError, ensure_transition
from .engines import Row, SqlEngine

OPERATIONAL_TABLES = (
    "bronze_receipt_uploads",
    "bronze_receipt_extractions",
    "ops_receipt_state",
    "ops_receipt_status_events",
    "ops_receipt_decisions",
    "ops_action_runs",
)


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: Any) -> Any:
    """Spark returns naive datetimes in the session time zone (UTC here); DuckDB returns aware ones."""
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _clean(row: Row) -> Row:
    return {k: as_utc(v) for k, v in row.items()}


class Repository:
    def __init__(self, engine: SqlEngine) -> None:
        self.engine = engine

    # ------------------------------------------------------------------ schema

    def init_schema(self) -> None:
        ddl_dir = resources.files("receipt_analyzer").joinpath("sql/ddl")
        for file in sorted(ddl_dir.iterdir(), key=lambda f: f.name):
            if file.name.endswith(".sql"):
                for statement in split_statements(file.read_text(encoding="utf-8")):
                    self.engine.execute(statement)

    # ------------------------------------------------------------------ uploads

    def insert_upload(
        self,
        *,
        receipt_id: str,
        file_uri: str,
        file_name: str,
        content_type: str,
        file_sha256: str,
        file_size_bytes: int,
        submitted_by: str | None,
        policy_id: str | None,
        processing_mode: ProcessingMode,
        source: str,
        uploaded_at: datetime,
    ) -> None:
        self.engine.execute(
            """
            INSERT INTO bronze_receipt_uploads (receipt_id, file_uri, file_name, content_type, file_sha256,
              file_size_bytes, submitted_by, policy_id, processing_mode, source, uploaded_at)
            VALUES (:receipt_id, :file_uri, :file_name, :content_type, :file_sha256, :file_size_bytes,
              :submitted_by, :policy_id, :processing_mode, :source, :uploaded_at)
            """,
            {
                "receipt_id": receipt_id,
                "file_uri": file_uri,
                "file_name": file_name,
                "content_type": content_type,
                "file_sha256": file_sha256,
                "file_size_bytes": file_size_bytes,
                "submitted_by": submitted_by,
                "policy_id": policy_id,
                "processing_mode": processing_mode.value,
                "source": source,
                "uploaded_at": uploaded_at,
            },
        )

    def get_upload(self, receipt_id: str) -> Row | None:
        rows = self.engine.query("SELECT * FROM bronze_receipt_uploads WHERE receipt_id = :id", {"id": receipt_id})
        return _clean(rows[0]) if rows else None

    # ------------------------------------------------------------------ status

    def get_state(self, receipt_id: str) -> Row | None:
        rows = self.engine.query("SELECT * FROM ops_receipt_state WHERE receipt_id = :id", {"id": receipt_id})
        return _clean(rows[0]) if rows else None

    def _insert_event(
        self, receipt_id: str, version: int, from_status: str | None, to_status: str, actor: str, comment: str | None
    ) -> str:
        event_id = new_id()
        self.engine.execute(
            """
            INSERT INTO ops_receipt_status_events (event_id, receipt_id, version, from_status, to_status, actor,
              comment, created_at)
            VALUES (:event_id, :receipt_id, :version, :from_status, :to_status, :actor, :comment, :created_at)
            """,
            {
                "event_id": event_id,
                "receipt_id": receipt_id,
                "version": version,
                "from_status": from_status,
                "to_status": to_status,
                "actor": actor,
                "comment": comment,
                "created_at": utcnow(),
            },
        )
        return event_id

    def create_state(self, receipt_id: str, actor: str) -> str:
        """New receipt → `in_progress` (version 1)."""
        ensure_transition(None, ReceiptStatus.IN_PROGRESS)
        self.engine.execute(
            """
            INSERT INTO ops_receipt_state (receipt_id, status, version, lease_owner, lease_until, attempts,
              updated_at, updated_by)
            VALUES (:id, :status, 1, NULL, NULL, 0, :now, :actor)
            """,
            {"id": receipt_id, "status": ReceiptStatus.IN_PROGRESS.value, "now": utcnow(), "actor": actor},
        )
        return self._insert_event(receipt_id, 1, None, ReceiptStatus.IN_PROGRESS.value, actor, "uploaded")

    def transition(
        self,
        receipt_id: str,
        target: ReceiptStatus,
        actor: str,
        comment: str | None = None,
        expected_version: int | None = None,
    ) -> str:
        """Validate and apply a status change; returns the event id.

        Raises `InvalidTransitionError` for transitions the state machine forbids and
        `ConcurrentUpdateError` if somebody else changed the receipt in the meantime.
        """
        state = self.get_state(receipt_id)
        if state is None:
            raise KeyError(f"unknown receipt {receipt_id}")
        current = ReceiptStatus(state["status"])
        version = int(state["version"])
        if expected_version is not None and expected_version != version:
            raise ConcurrentUpdateError(f"{receipt_id}: expected version {expected_version}, found {version}")
        ensure_transition(current, target)
        affected = self.engine.execute(
            """
            UPDATE ops_receipt_state
            SET status = :target, version = version + 1, lease_owner = NULL, lease_until = NULL,
                updated_at = :now, updated_by = :actor
            WHERE receipt_id = :id AND version = :version
            """,
            {"target": target.value, "now": utcnow(), "actor": actor, "id": receipt_id, "version": version},
        )
        if affected == 0:
            raise ConcurrentUpdateError(f"{receipt_id} was changed concurrently")
        return self._insert_event(receipt_id, version + 1, current.value, target.value, actor, comment)

    def acquire_lease(self, receipt_id: str, owner: str, lease_seconds: int) -> bool:
        """Claim an `in_progress` receipt for processing. Expired leases can be taken over."""
        now = utcnow()
        affected = self.engine.execute(
            """
            UPDATE ops_receipt_state
            SET lease_owner = :owner, lease_until = :until, attempts = attempts + 1, updated_at = :now
            WHERE receipt_id = :id AND status = 'in_progress' AND (lease_until IS NULL OR lease_until < :now)
            """,
            {"owner": owner, "until": now + timedelta(seconds=lease_seconds), "now": now, "id": receipt_id},
        )
        if affected >= 0:
            return affected > 0
        state = self.get_state(receipt_id)  # engines that do not report affected rows
        return bool(state and state["lease_owner"] == owner)

    def pending_receipt_ids(self, limit: int = 50, max_attempts: int = 5) -> list[str]:
        rows = self.engine.query(
            f"""
            SELECT s.receipt_id FROM ops_receipt_state s
            WHERE s.status = 'in_progress' AND (s.lease_until IS NULL OR s.lease_until < :now)
              AND s.attempts < :max_attempts
            ORDER BY s.updated_at
            LIMIT {int(limit)}
            """,
            {"now": utcnow(), "max_attempts": max_attempts},
        )
        return [r["receipt_id"] for r in rows]

    def stuck_receipt_ids(self, max_attempts: int = 5) -> list[str]:
        rows = self.engine.query(
            "SELECT receipt_id FROM ops_receipt_state WHERE status = 'in_progress' AND attempts >= :max_attempts",
            {"max_attempts": max_attempts},
        )
        return [r["receipt_id"] for r in rows]

    # ------------------------------------------------------------------ extractions and decisions

    def insert_extraction(self, receipt_id: str, run: ExtractionRun) -> str:
        extraction_id = new_id()
        self.engine.execute(
            """
            INSERT INTO bronze_receipt_extractions (extraction_id, receipt_id, extractor, model, prompt_version,
              payload_json, raw_response, error, input_tokens, output_tokens, latency_ms, extracted_at)
            VALUES (:extraction_id, :receipt_id, :extractor, :model, :prompt_version, :payload_json, :raw_response,
              :error, :input_tokens, :output_tokens, :latency_ms, :extracted_at)
            """,
            {
                "extraction_id": extraction_id,
                "receipt_id": receipt_id,
                "extractor": run.extractor,
                "model": run.model,
                "prompt_version": run.prompt_version,
                "payload_json": run.extraction.model_dump_json(),
                "raw_response": run.raw_response,
                "error": run.error,
                "input_tokens": run.input_tokens,
                "output_tokens": run.output_tokens,
                "latency_ms": run.latency_ms,
                "extracted_at": utcnow(),
            },
        )
        return extraction_id

    def latest_extraction(self, receipt_id: str) -> Row | None:
        rows = self.engine.query(
            """
            SELECT * FROM bronze_receipt_extractions WHERE receipt_id = :id
            ORDER BY extracted_at DESC LIMIT 1
            """,
            {"id": receipt_id},
        )
        return _clean(rows[0]) if rows else None

    def insert_decision(
        self,
        *,
        receipt_id: str,
        extraction_id: str | None,
        source: str,
        policy_id: str | None,
        outcome: str,
        claimed_amount: float | None,
        eligible_amount: float,
        currency: str | None,
        findings: list[dict[str, Any]],
        evaluations: list[dict[str, Any]] | None,
        rules_version: str | None,
        decided_by: str,
    ) -> str:
        decision_id = new_id()
        self.engine.execute(
            """
            INSERT INTO ops_receipt_decisions (decision_id, receipt_id, extraction_id, source, policy_id, outcome,
              claimed_amount, eligible_amount, currency, findings_json, evaluations_json, rules_version, decided_by,
              decided_at)
            VALUES (:decision_id, :receipt_id, :extraction_id, :source, :policy_id, :outcome,
              CAST(:claimed AS DECIMAL(12, 2)), CAST(:eligible AS DECIMAL(12, 2)), :currency, :findings,
              :evaluations, :rules_version, :decided_by, :decided_at)
            """,
            {
                "decision_id": decision_id,
                "receipt_id": receipt_id,
                "extraction_id": extraction_id,
                "source": source,
                "policy_id": policy_id,
                "outcome": outcome,
                "claimed": None if claimed_amount is None else round(claimed_amount, 2),
                "eligible": round(eligible_amount, 2),
                "currency": currency,
                "findings": json.dumps(findings, ensure_ascii=False),
                "evaluations": None if evaluations is None else json.dumps(evaluations, ensure_ascii=False),
                "rules_version": rules_version,
                "decided_by": decided_by,
                "decided_at": utcnow(),
            },
        )
        return decision_id

    def insert_rules_decision(self, decision: Decision, extraction_id: str) -> str:
        return self.insert_decision(
            receipt_id=decision.receipt_id,
            extraction_id=extraction_id,
            source="rules",
            policy_id=decision.policy_id,
            outcome=decision.outcome.value,
            claimed_amount=decision.claimed_amount,
            eligible_amount=decision.eligible_amount,
            currency=decision.currency,
            findings=[f.model_dump(mode="json") for f in decision.findings],
            evaluations=[e.model_dump(mode="json") for e in decision.evaluations],
            rules_version=decision.rules_version,
            decided_by="system:rules",
        )

    def latest_decision(self, receipt_id: str) -> Row | None:
        rows = self.engine.query(
            "SELECT * FROM ops_receipt_decisions WHERE receipt_id = :id ORDER BY decided_at DESC LIMIT 1",
            {"id": receipt_id},
        )
        if not rows:
            return None
        row = _clean(rows[0])
        row["findings"] = json.loads(row.pop("findings_json") or "[]")
        row["evaluations"] = json.loads(row.pop("evaluations_json") or "null")
        for key in ("claimed_amount", "eligible_amount"):
            row[key] = None if row[key] is None else float(row[key])
        return row

    # ------------------------------------------------------------------ duplicates

    def duplicate_file_of(self, sha256: str, receipt_id: str) -> str | None:
        """An earlier, not rejected receipt with byte-identical content."""
        rows = self.engine.query(
            """
            SELECT u.receipt_id FROM bronze_receipt_uploads u
            JOIN ops_receipt_state s ON s.receipt_id = u.receipt_id
            WHERE u.file_sha256 = :sha AND u.receipt_id <> :id
              AND s.status NOT IN ('auto_rejected', 'manual_rejected')
              AND u.uploaded_at <= (SELECT uploaded_at FROM bronze_receipt_uploads WHERE receipt_id = :id)
            ORDER BY u.uploaded_at LIMIT 1
            """,
            {"sha": sha256, "id": receipt_id},
        )
        return rows[0]["receipt_id"] if rows else None

    def possible_duplicates(self, ex: ReceiptExtraction, receipt_id: str) -> tuple[str, ...]:
        """Other live receipts with the same merchant, date and total (e.g. a photo and a scan)."""
        name = (ex.retailer.name if ex.retailer else None) or ""
        if not name or ex.purchase_date is None or ex.total_amount is None:
            return ()
        rows = self.engine.query(
            """
            SELECT DISTINCT e.receipt_id FROM bronze_receipt_extractions e
            JOIN ops_receipt_state s ON s.receipt_id = e.receipt_id
            WHERE e.receipt_id <> :id
              AND s.status NOT IN ('auto_rejected', 'manual_rejected')
              AND lower(get_json_object(e.payload_json, '$.retailer.name')) = lower(:name)
              AND get_json_object(e.payload_json, '$.purchase_date') = :purchase_date
              AND abs(CAST(get_json_object(e.payload_json, '$.total_amount') AS DOUBLE) - :total) < 0.005
            """,
            {"id": receipt_id, "name": name, "purchase_date": ex.purchase_date.isoformat(), "total": ex.total_amount},
        )
        return tuple(sorted(r["receipt_id"] for r in rows))

    # ------------------------------------------------------------------ read models

    def get_view(self, receipt_id: str) -> ReceiptView | None:
        upload = self.get_upload(receipt_id)
        state = self.get_state(receipt_id)
        if upload is None or state is None:
            return None
        extraction_row = self.latest_extraction(receipt_id)
        extraction = None
        meta: dict[str, Any] = {}
        if extraction_row is not None:
            extraction = ReceiptExtraction.model_validate_json(extraction_row["payload_json"])
            meta = {k: v for k, v in extraction_row.items() if k not in {"payload_json", "raw_response"}}
        events = [
            _clean(r)
            for r in self.engine.query(
                "SELECT * FROM ops_receipt_status_events WHERE receipt_id = :id ORDER BY version", {"id": receipt_id}
            )
        ]
        runs = [
            _clean(r)
            for r in self.engine.query(
                "SELECT * FROM ops_action_runs WHERE receipt_id = :id ORDER BY created_at", {"id": receipt_id}
            )
        ]
        return ReceiptView(
            receipt_id=receipt_id,
            status=ReceiptStatus(state["status"]),
            version=int(state["version"]),
            submitted_by=upload["submitted_by"],
            policy_id=upload["policy_id"],
            file_name=upload["file_name"],
            file_uri=upload["file_uri"],
            content_type=upload["content_type"],
            processing_mode=ProcessingMode(upload["processing_mode"]),
            uploaded_at=upload["uploaded_at"],
            updated_at=state["updated_at"],
            extraction=extraction,
            extraction_meta=meta,
            decision=self.latest_decision(receipt_id),
            events=events,
            action_runs=runs,
        )

    def list_receipts(
        self, status: ReceiptStatus | None = None, submitted_by: str | None = None, limit: int = 200
    ) -> list[Row]:
        rows = self.engine.query(
            f"""
            WITH latest_decision AS (
              SELECT receipt_id, policy_id, outcome, claimed_amount, eligible_amount, currency, findings_json
              FROM ops_receipt_decisions
              QUALIFY row_number() OVER (PARTITION BY receipt_id ORDER BY decided_at DESC) = 1
            )
            SELECT u.receipt_id, u.file_name, u.submitted_by, u.uploaded_at, u.processing_mode,
                   coalesce(d.policy_id, u.policy_id) AS policy_id, s.status, s.version, s.updated_at,
                   d.claimed_amount, d.eligible_amount, d.currency, d.findings_json
            FROM bronze_receipt_uploads u
            JOIN ops_receipt_state s ON s.receipt_id = u.receipt_id
            LEFT JOIN latest_decision d ON d.receipt_id = u.receipt_id
            WHERE (:status IS NULL OR s.status = :status)
              AND (:submitted_by IS NULL OR u.submitted_by = :submitted_by)
            ORDER BY u.uploaded_at DESC
            LIMIT {int(limit)}
            """,
            {"status": status.value if status else None, "submitted_by": submitted_by},
        )
        out = []
        for raw in rows:
            row = _clean(raw)
            row["findings"] = json.loads(row.pop("findings_json") or "[]")
            for key in ("claimed_amount", "eligible_amount"):
                row[key] = None if row[key] is None else float(row[key])
            out.append(row)
        return out

    def status_counts(self) -> dict[str, int]:
        rows = self.engine.query("SELECT status, count(*) AS n FROM ops_receipt_state GROUP BY status")
        return {r["status"]: int(r["n"]) for r in rows}

    def user_activities(self, limit: int = 100) -> list[Row]:
        """Latest submissions and reviews (the `/user-activities` observability endpoint)."""
        rows = self.engine.query(
            f"""
            SELECT created_at AS at, actor, receipt_id, to_status AS activity, comment
            FROM ops_receipt_status_events
            ORDER BY created_at DESC LIMIT {int(limit)}
            """
        )
        return [_clean(r) for r in rows]

    # ------------------------------------------------------------------ action runs (dispatcher)

    def dispatchable_events(self, statuses: list[str], action_name: str, now: datetime, limit: int) -> list[Row]:
        """Current status events in `statuses` without a finished run of `action_name`, plus due retries."""
        if not statuses:
            return []
        status_list = ", ".join(f"'{ReceiptStatus(s).value}'" for s in statuses)  # validated enum values
        rows = self.engine.query(
            f"""
            SELECT e.event_id, e.receipt_id, e.version, e.to_status, e.created_at,
                   r.action_run_id, r.attempts, r.status AS run_status
            FROM ops_receipt_status_events e
            JOIN ops_receipt_state s ON s.receipt_id = e.receipt_id AND s.version = e.version
            LEFT JOIN ops_action_runs r ON r.event_id = e.event_id AND r.action_name = :action
            WHERE e.to_status IN ({status_list})
              AND (r.action_run_id IS NULL OR (r.status IN ('pending', 'failed') AND r.next_attempt_at <= :now))
            ORDER BY e.created_at
            LIMIT {int(limit)}
            """,
            {"action": action_name, "now": now},
        )
        return [_clean(r) for r in rows]

    def record_action_run(
        self,
        *,
        action_run_id: str | None,
        event_id: str,
        receipt_id: str,
        action_name: str,
        status: str,
        attempts: int,
        http_status: int | None,
        error: str | None,
        response_excerpt: str | None,
        next_attempt_at: datetime | None,
    ) -> str:
        now = utcnow()
        params = {
            "event_id": event_id,
            "receipt_id": receipt_id,
            "action": action_name,
            "status": status,
            "attempts": attempts,
            "http_status": http_status,
            "error": error,
            "excerpt": response_excerpt,
            "next_at": next_attempt_at,
            "now": now,
        }
        if action_run_id is None:
            action_run_id = new_id()
            self.engine.execute(
                """
                INSERT INTO ops_action_runs (action_run_id, event_id, receipt_id, action_name, status, attempts,
                  last_http_status, last_error, response_excerpt, next_attempt_at, created_at, updated_at)
                VALUES (:id, :event_id, :receipt_id, :action, :status, :attempts, :http_status, :error, :excerpt,
                  :next_at, :now, :now)
                """,
                {"id": action_run_id, **params},
            )
        else:
            self.engine.execute(
                """
                UPDATE ops_action_runs
                SET status = :status, attempts = :attempts, last_http_status = :http_status, last_error = :error,
                    response_excerpt = :excerpt, next_attempt_at = :next_at, updated_at = :now
                WHERE action_run_id = :id
                """,
                {
                    "id": action_run_id,
                    **{k: v for k, v in params.items() if k not in {"event_id", "receipt_id", "action"}},
                },
            )
        return action_run_id

    def action_run_counts(self) -> dict[str, int]:
        rows = self.engine.query("SELECT status, count(*) AS n FROM ops_action_runs GROUP BY status")
        return {r["status"]: int(r["n"]) for r in rows}

    # ------------------------------------------------------------------ misc

    def receipts_since(self, since: date) -> int:
        rows = self.engine.query(
            "SELECT count(*) AS n FROM bronze_receipt_uploads WHERE uploaded_at >= :since",
            {"since": datetime.combine(since, datetime.min.time(), tzinfo=UTC)},
        )
        return int(rows[0]["n"])
