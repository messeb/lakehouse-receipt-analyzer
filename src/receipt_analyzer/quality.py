"""Data quality checks (Data QoS) on the operational, silver and gold tables.

Each check is one SQL query returning `ok` (boolean) and `observed` (string). `error`
checks fail the Databricks job; `warn` checks are reported only. Results are appended to
`ops_data_quality_results` and served by the `/quality` endpoint.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from .storage.engines import SqlEngine
from .storage.repository import new_id


@dataclass(frozen=True)
class Check:
    name: str
    dimension: str
    severity: str  # error | warn
    sql: str
    needs: tuple[str, ...] = ()


@dataclass(frozen=True)
class CheckResult:
    name: str
    dimension: str
    severity: str
    ok: bool
    observed: str


CHECKS: list[Check] = [
    Check(
        "every_upload_has_a_status",
        "completeness",
        "error",
        """SELECT count(*) = 0 AS ok, CAST(count(*) AS STRING) AS observed
           FROM bronze_receipt_uploads u LEFT JOIN ops_receipt_state s ON s.receipt_id = u.receipt_id
           WHERE s.receipt_id IS NULL""",
    ),
    Check(
        "status_values_valid",
        "validity",
        "error",
        """SELECT count(*) = 0 AS ok, CAST(count(*) AS STRING) AS observed FROM ops_receipt_state
           WHERE status NOT IN ('in_progress', 'auto_validated', 'manual_validation_needed', 'manual_validated',
                                'auto_rejected', 'manual_rejected')""",
    ),
    Check(
        "status_version_matches_event_log",
        "consistency",
        "error",
        """SELECT count(*) = 0 AS ok, CAST(count(*) AS STRING) AS observed FROM ops_receipt_state s
           LEFT JOIN (SELECT receipt_id, max(version) AS v, count(*) AS n FROM ops_receipt_status_events
                      GROUP BY receipt_id) e ON e.receipt_id = s.receipt_id
           WHERE e.v IS NULL OR e.v <> s.version OR e.n <> s.version""",
    ),
    Check(
        "receipt_id_unique",
        "uniqueness",
        "error",
        """SELECT count(*) = 0 AS ok, CAST(count(*) AS STRING) AS observed FROM (
             SELECT receipt_id FROM gold_receipts GROUP BY receipt_id HAVING count(*) > 1) d""",
        needs=("gold_receipts",),
    ),
    Check(
        "payable_receipts_have_amount",
        "accuracy",
        "error",
        """SELECT count(*) = 0 AS ok, CAST(count(*) AS STRING) AS observed FROM gold_receipts
           WHERE is_payable AND (payable_amount IS NULL OR payable_amount <= 0)""",
        needs=("gold_receipts",),
    ),
    Check(
        "eligible_not_above_claimed",
        "accuracy",
        "warn",
        """SELECT count(*) = 0 AS ok, CAST(count(*) AS STRING) AS observed FROM ops_receipt_decisions
           WHERE source = 'rules' AND claimed_amount IS NOT NULL AND eligible_amount > claimed_amount + 0.01""",
    ),
    Check(
        "no_negative_amounts",
        "validity",
        "error",
        """SELECT count(*) = 0 AS ok, CAST(count(*) AS STRING) AS observed FROM ops_receipt_decisions
           WHERE eligible_amount < 0""",
    ),
    Check(
        "no_receipt_stuck_in_progress",
        "timeliness",
        "warn",
        """SELECT count(*) = 0 AS ok, CAST(count(*) AS STRING) AS observed FROM ops_receipt_state
           WHERE status = 'in_progress' AND updated_at < current_timestamp() - INTERVAL 30 MINUTES""",
    ),
    Check(
        "no_dead_actions",
        "timeliness",
        "warn",
        """SELECT count(*) = 0 AS ok, CAST(count(*) AS STRING) AS observed FROM ops_action_runs
           WHERE status = 'dead'""",
    ),
    Check(
        "extraction_error_rate_below_20pct",
        "completeness",
        "warn",
        """SELECT coalesce(avg(CASE WHEN error IS NULL THEN 0.0 ELSE 1.0 END), 0) < 0.2 AS ok,
                  CAST(round(coalesce(avg(CASE WHEN error IS NULL THEN 0.0 ELSE 1.0 END), 0), 3) AS STRING) AS observed
           FROM bronze_receipt_extractions WHERE extracted_at >= current_timestamp() - INTERVAL 1 DAY""",
    ),
]


def run_checks(engine: SqlEngine, *, persist: bool = True) -> list[CheckResult]:
    results: list[CheckResult] = []
    for check in CHECKS:
        if any(not engine.table_exists(t) for t in check.needs):
            results.append(CheckResult(check.name, check.dimension, check.severity, True, "skipped: run the pipeline"))
            continue
        row = engine.query(check.sql)[0]
        results.append(CheckResult(check.name, check.dimension, check.severity, bool(row["ok"]), str(row["observed"])))
    if persist:
        run_id, run_at = new_id(), datetime.now(UTC)
        for r in results:
            engine.execute(
                """INSERT INTO ops_data_quality_results (run_id, check_name, dimension, severity, ok, observed, run_at)
                   VALUES (:run_id, :name, :dimension, :severity, :ok, :observed, :run_at)""",
                {
                    "run_id": run_id,
                    "name": r.name,
                    "dimension": r.dimension,
                    "severity": r.severity,
                    "ok": r.ok,
                    "observed": r.observed,
                    "run_at": run_at,
                },
            )
    return results


def failed_errors(results: list[CheckResult]) -> list[CheckResult]:
    return [r for r in results if not r.ok and r.severity == "error"]
