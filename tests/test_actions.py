from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from receipt_analyzer.actions import (
    Action,
    ActionConfig,
    ActionDispatcher,
    MissingVariableError,
    interpolate,
    load_actions,
)
from receipt_analyzer.models import ReceiptStatus
from receipt_analyzer.service import ReceiptService
from receipt_analyzer.storage.repository import utcnow

ROOT = Path(__file__).resolve().parents[1]


def config(*actions: Action, max_attempts: int = 3) -> ActionConfig:
    return ActionConfig.model_validate(
        {
            "version": "1",
            "defaults": {"max_attempts": max_attempts, "backoff_seconds": 60},
            "actions": [a.model_dump() for a in actions],
        }
    )


PAYOUT = Action(
    name="payout",
    on_status=[ReceiptStatus.AUTO_VALIDATED, ReceiptStatus.MANUAL_VALIDATED],
    url="https://pay.example/api",
    headers={"Authorization": "Bearer ${TOKEN}"},
)
NOTIFY = Action(name="notify", on_status=[ReceiptStatus.MANUAL_VALIDATION_NEEDED], url="https://notify.example/hook")


class Recorder:
    def __init__(self, statuses: list[int] | None = None) -> None:
        self.calls: list[httpx.Request] = []
        self.statuses = statuses or [200]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        code = self.statuses[min(len(self.calls) - 1, len(self.statuses) - 1)]
        return httpx.Response(code, json={"ok": code < 400})


def dispatcher(service: ReceiptService, cfg: ActionConfig, rec: Recorder) -> ActionDispatcher:
    return ActionDispatcher(
        service.repo, cfg, http=httpx.Client(transport=httpx.MockTransport(rec)), env={"TOKEN": "s3cret"}
    )


def submit(service: ReceiptService, samples_dir: Path, name: str, policy: str) -> str:
    p = samples_dir / name
    return service.submit(p.read_bytes(), p.name, policy_id=policy, submitted_by="jana").receipt_id


def test_payout_called_once_with_payload_and_idempotency(service: ReceiptService, samples_dir: Path) -> None:
    rid = submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries")
    rec = Recorder()
    d = dispatcher(service, config(PAYOUT, NOTIFY), rec)
    assert dict(d.run_once().counts) == {"payout:succeeded": 1}
    assert d.run_once().total == 0  # idempotent
    request = rec.calls[0]
    body = json.loads(request.content)
    assert body["receipt_id"] == rid and body["status"] == "auto_validated" and body["eligible_amount"] == 19.6
    assert body["submitted_by"] == "jana"
    assert request.headers["Authorization"] == "Bearer s3cret"
    assert request.headers["Idempotency-Key"] == f"{body['event_id']}:payout"
    view = service.get(rid)
    assert view is not None and view.action_runs[0]["status"] == "succeeded"


def test_retry_with_backoff_then_dead(service: ReceiptService, samples_dir: Path) -> None:
    submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries")
    rec = Recorder([503])
    d = dispatcher(service, config(PAYOUT, max_attempts=3), rec)
    now = utcnow()
    assert dict(d.run_once(now=now).counts) == {"payout:failed": 1}
    assert d.run_once(now=now).total == 0  # not due yet
    assert dict(d.run_once(now=now + timedelta(seconds=61)).counts) == {"payout:failed": 1}
    assert d.run_once(now=now + timedelta(seconds=61 + 119)).total == 0  # backoff doubled to 120 s
    assert dict(d.run_once(now=now + timedelta(seconds=61 + 121)).counts) == {"payout:dead": 1}
    assert d.run_once(now=now + timedelta(days=1)).total == 0
    assert len(rec.calls) == 3


def test_retry_then_success(service: ReceiptService, samples_dir: Path) -> None:
    submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries")
    rec = Recorder([500, 200])
    d = dispatcher(service, config(PAYOUT), rec)
    now = utcnow()
    d.run_once(now=now)
    assert dict(d.run_once(now=now + timedelta(minutes=2)).counts) == {"payout:succeeded": 1}
    assert service.repo.action_run_counts() == {"succeeded": 1}


def test_non_retryable_client_error(service: ReceiptService, samples_dir: Path) -> None:
    submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries")
    assert dict(dispatcher(service, config(PAYOUT), Recorder([400])).run_once().counts) == {"payout:dead": 1}


def test_stale_events_are_not_dispatched(service: ReceiptService, samples_dir: Path) -> None:
    rid = submit(service, samples_dir, "hotel-missing-dates.png", "business-trip-hotel")
    service.review(rid, reviewer="finance", approve=True, eligible_amount=137.0)  # before the dispatcher ran
    rec = Recorder()
    report = dispatcher(service, config(PAYOUT, NOTIFY), rec).run_once()
    assert dict(report.counts) == {"payout:succeeded": 1}  # no reviewer notification for the old status
    assert json.loads(rec.calls[0].content)["decision_source"] == "manual"


def test_missing_variable_is_dead(service: ReceiptService, samples_dir: Path) -> None:
    submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries")
    d = ActionDispatcher(
        service.repo, config(PAYOUT), http=httpx.Client(transport=httpx.MockTransport(Recorder())), env={}
    )
    assert dict(d.run_once().counts) == {"payout:dead": 1}


def test_dry_run_records_nothing(service: ReceiptService, samples_dir: Path) -> None:
    submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries")
    rec = Recorder()
    d = ActionDispatcher(
        service.repo,
        config(PAYOUT),
        http=httpx.Client(transport=httpx.MockTransport(rec)),
        env={"TOKEN": "x"},
        dry_run=True,
    )
    assert dict(d.run_once().counts) == {"payout:dry_run": 1}
    assert rec.calls == [] and service.repo.action_run_counts() == {}


def test_log_action(service: ReceiptService, samples_dir: Path, tmp_path: Path) -> None:
    submit(service, samples_dir, "grocery-outside-range.png", "team-offsite-groceries")
    action = Action(
        name="notify", on_status=[ReceiptStatus.AUTO_REJECTED], kind="log", path=str(tmp_path / "out.jsonl")
    )
    ActionDispatcher(service.repo, config(action)).run_once()
    line = json.loads((tmp_path / "out.jsonl").read_text().splitlines()[0])
    assert line["status"] == "auto_rejected" and "outside" in line["reasons"][0]


def test_databricks_job_action(service: ReceiptService, samples_dir: Path) -> None:
    submit(service, samples_dir, "grocery-offsite-ok.png", "team-offsite-groceries")

    class Jobs:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        def run_now(self, **kwargs: object) -> object:
            self.calls.append(kwargs)
            return type("Run", (), {"run_id": 42})()

    client = type("Client", (), {"jobs": Jobs()})()
    action = Action(name="payout-job", on_status=[ReceiptStatus.AUTO_VALIDATED], kind="databricks_job", job_id="123")
    report = ActionDispatcher(service.repo, config(action), databricks_client=client).run_once()
    assert dict(report.counts) == {"payout-job:succeeded": 1}
    call = client.jobs.calls[0]
    assert call["job_id"] == 123 and call["job_parameters"]["status"] == "auto_validated"  # type: ignore[index]


def test_interpolate() -> None:
    assert interpolate("${A}-${B:-x}", {"A": "1"}) == "1-x"
    with pytest.raises(MissingVariableError):
        interpolate("${MISSING}", {})


def test_shipped_configs_load() -> None:
    assert {a.name for a in load_actions(ROOT / "config/actions.yaml").actions} >= {"payout", "notify-reviewers"}
    assert load_actions(ROOT / "config/actions.demo.yaml").actions[0].kind == "log"
