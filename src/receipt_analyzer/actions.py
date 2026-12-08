"""Status-driven actions: call endpoints when receipts reach a status (cron-style dispatcher).

The dispatcher is a transactional-outbox poller. Each run (cron, a Databricks job schedule or
`receipt-analyzer dispatch --loop`) looks at the status event log and, for every configured
action, calls its endpoint once per *current* status event:

* idempotent: one `ops_action_runs` row per (event_id, action); the receiver also gets an
  `Idempotency-Key` header, so a retry after a timeout cannot pay twice
* only current events: if a receipt moved on (e.g. was reviewed) before the run, stale
  actions for the old status are not sent
* retries with exponential backoff; non-retryable HTTP 4xx and exhausted retries end as `dead`

Action kinds: `http` (webhook/REST endpoint), `databricks_job` (jobs.run_now with the
payload as job parameters) and `log` (append to a JSONL file; for demos and tests).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field

from .models import ReceiptStatus
from .storage.repository import Repository, utcnow

log = logging.getLogger(__name__)

_VAR = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")
RETRYABLE_4XX = {408, 409, 425, 429}


class MissingVariableError(KeyError):
    pass


def interpolate(value: str, env: Mapping[str, str] | None = None) -> str:
    """`${VAR}` (required) and `${VAR:-default}` from the environment."""
    source: Mapping[str, str] = os.environ if env is None else env

    def sub(match: re.Match[str]) -> str:
        name, default = match.group(1), match.group(2)
        if source.get(name):
            return source[name]
        if default is not None:
            return default
        raise MissingVariableError(name)

    return _VAR.sub(sub, value)


class ActionDefaults(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeout_seconds: float = 10.0
    max_attempts: int = 6
    backoff_seconds: int = 60
    max_backoff_seconds: int = 3600


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{1,62}$")
    description: str = ""
    enabled: bool = True
    on_status: list[ReceiptStatus]
    kind: Literal["http", "databricks_job", "log"] = "http"
    # http
    method: Literal["POST", "PUT", "PATCH"] = "POST"
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    # databricks_job
    job_id: str | None = None
    # log
    path: str | None = None
    # overrides
    timeout_seconds: float | None = None
    max_attempts: int | None = None


class ActionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    defaults: ActionDefaults = Field(default_factory=ActionDefaults)
    actions: list[Action]

    def for_status(self, status: ReceiptStatus) -> list[Action]:
        return [a for a in self.actions if a.enabled and status in a.on_status]


def load_actions(path: str | Path) -> ActionConfig:
    return ActionConfig.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


@dataclass
class Outcome:
    ok: bool
    retryable: bool = True
    http_status: int | None = None
    error: str | None = None
    excerpt: str | None = None


@dataclass
class DispatchReport:
    counts: Counter[str] = field(default_factory=Counter)
    details: list[dict[str, Any]] = field(default_factory=list)

    def add(self, action: str, receipt_id: str, status: str) -> None:
        self.counts[f"{action}:{status}"] += 1
        self.details.append({"action": action, "receipt_id": receipt_id, "result": status})

    @property
    def total(self) -> int:
        return sum(self.counts.values())


class ActionDispatcher:
    def __init__(
        self,
        repo: Repository,
        config: ActionConfig,
        *,
        http: httpx.Client | None = None,
        env: dict[str, str] | None = None,
        databricks_client: Any = None,
        dry_run: bool = False,
    ) -> None:
        self.repo = repo
        self.config = config
        self.http = http or httpx.Client(follow_redirects=False)
        self.env = env
        self._databricks = databricks_client
        self.dry_run = dry_run

    # ------------------------------------------------------------------ payload

    def payload(self, event: dict[str, Any]) -> dict[str, Any]:
        receipt_id = event["receipt_id"]
        upload = self.repo.get_upload(receipt_id) or {}
        decision = self.repo.latest_decision(receipt_id) or {}
        return {
            "event_id": event["event_id"],
            "receipt_id": receipt_id,
            "status": event["to_status"],
            "status_version": event["version"],
            "status_changed_at": event["created_at"].isoformat(),
            "submitted_by": upload.get("submitted_by"),
            "file_name": upload.get("file_name"),
            "policy_id": decision.get("policy_id") or upload.get("policy_id"),
            "claimed_amount": decision.get("claimed_amount"),
            "eligible_amount": decision.get("eligible_amount"),
            "currency": decision.get("currency"),
            "decision_source": decision.get("source"),
            "reasons": [f["message"] for f in decision.get("findings", []) if f.get("severity") != "info"],
        }

    # ------------------------------------------------------------------ executors

    def _http(self, action: Action, payload: dict[str, Any], key: str) -> Outcome:
        if not action.url:
            return Outcome(ok=False, retryable=False, error="action has no url")
        url = interpolate(action.url, self.env)
        headers = {k: interpolate(v, self.env) for k, v in action.headers.items()}
        headers.setdefault("Content-Type", "application/json")
        headers["Idempotency-Key"] = key
        timeout = action.timeout_seconds or self.config.defaults.timeout_seconds
        try:
            response = self.http.request(action.method, url, json=payload, headers=headers, timeout=timeout)
        except httpx.HTTPError as exc:
            return Outcome(ok=False, error=f"{type(exc).__name__}: {exc}")
        excerpt = response.text[:500]
        if response.is_success:
            return Outcome(ok=True, http_status=response.status_code, excerpt=excerpt)
        retryable = response.status_code >= 500 or response.status_code in RETRYABLE_4XX
        return Outcome(
            ok=False,
            retryable=retryable,
            http_status=response.status_code,
            error=f"HTTP {response.status_code}",
            excerpt=excerpt,
        )

    def _databricks_job(self, action: Action, payload: dict[str, Any], key: str) -> Outcome:
        if not action.job_id:
            return Outcome(ok=False, retryable=False, error="action has no job_id")
        if self._databricks is None:
            from databricks.sdk import WorkspaceClient

            self._databricks = WorkspaceClient()
        params = {k: "" if v is None else str(v) for k, v in payload.items() if not isinstance(v, list)}
        params["reasons"] = json.dumps(payload["reasons"], ensure_ascii=False)
        try:
            run = self._databricks.jobs.run_now(
                job_id=int(interpolate(action.job_id, self.env)), job_parameters=params, idempotency_token=key[:64]
            )
        except Exception as exc:
            return Outcome(ok=False, error=f"{type(exc).__name__}: {exc}"[:500])
        return Outcome(ok=True, excerpt=f"run_id={getattr(run, 'run_id', None)}")

    def _log(self, action: Action, payload: dict[str, Any], key: str) -> Outcome:
        path = Path(interpolate(action.path or "data/outbox/actions.jsonl", self.env))
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"action": action.name, "idempotency_key": key, **payload}, ensure_ascii=False) + "\n")
        return Outcome(ok=True, excerpt=str(path))

    def execute(self, action: Action, payload: dict[str, Any]) -> Outcome:
        key = f"{payload['event_id']}:{action.name}"
        try:
            if action.kind == "http":
                return self._http(action, payload, key)
            if action.kind == "databricks_job":
                return self._databricks_job(action, payload, key)
            return self._log(action, payload, key)
        except MissingVariableError as exc:
            return Outcome(ok=False, retryable=False, error=f"missing environment variable {exc.args[0]}")

    # ------------------------------------------------------------------ run

    def _backoff(self, attempts: int) -> timedelta:
        d = self.config.defaults
        return timedelta(seconds=min(d.backoff_seconds * 2 ** (attempts - 1), d.max_backoff_seconds))

    def run_once(self, limit: int = 200, now: datetime | None = None) -> DispatchReport:
        report = DispatchReport()
        now = now or utcnow()
        for action in self.config.actions:
            if not action.enabled:
                continue
            statuses = [s.value for s in action.on_status]
            for event in self.repo.dispatchable_events(statuses, action.name, now, limit):
                payload = self.payload(event)
                attempts = int(event["attempts"] or 0) + 1
                if self.dry_run:
                    report.add(action.name, event["receipt_id"], "dry_run")
                    log.info("[dry-run] %s %s %s", action.name, event["receipt_id"], payload["status"])
                    continue
                outcome = self.execute(action, payload)
                max_attempts = action.max_attempts or self.config.defaults.max_attempts
                if outcome.ok:
                    status, next_at = "succeeded", None
                elif not outcome.retryable or attempts >= max_attempts:
                    status, next_at = "dead", None
                else:
                    status, next_at = "failed", now + self._backoff(attempts)
                self.repo.record_action_run(
                    action_run_id=event["action_run_id"],
                    event_id=event["event_id"],
                    receipt_id=event["receipt_id"],
                    action_name=action.name,
                    status=status,
                    attempts=attempts,
                    http_status=outcome.http_status,
                    error=outcome.error,
                    response_excerpt=outcome.excerpt,
                    next_attempt_at=next_at,
                )
                report.add(action.name, event["receipt_id"], status)
                log.info("%s %s -> %s %s", action.name, event["receipt_id"], status, outcome.error or "")
        return report

    def run_forever(self, interval_seconds: int = 60, limit: int = 200) -> None:  # pragma: no cover - loop
        while True:
            report = self.run_once(limit=limit)
            if report.total:
                log.info("dispatched %s", dict(report.counts))
            time.sleep(interval_seconds)
