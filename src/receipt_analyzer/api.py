"""REST API (optional `api` extra): the product's programmatic input port and its sidecar.

* Input port: `POST /receipts` (sync → 200 with the decision, async → 202 with a Location)
* Workflow:   `GET /receipts/{id}`, `POST /receipts/{id}/review|appeal|reprocess`
* Discovery:  `GET /products`, `GET /contracts[/{id}]`, `GET /policies`
* Observability: `GET /quality`, `GET /service-levels`, `GET /user-activities`
* Control:    `POST /pipelines/{name}/run` (worker, dispatch, medallion)
* Local mocks: `POST /mock/payout`, `POST /mock/notify` (targets of config/actions.yaml)

Start: `receipt-analyzer serve-api` or `uv run uvicorn receipt_analyzer.api:app`.
Authentication is expected in front of the API (Databricks Apps, an API gateway, ...).
"""

from __future__ import annotations

import logging
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import yaml
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import __version__
from .extraction.base import UnsupportedDocumentError
from .models import ProcessingMode, ReceiptStatus
from .runtime import default_service
from .service import ReceiptService
from .settings import get_settings
from .status import ConcurrentUpdateError, InvalidTransitionError

log = logging.getLogger(__name__)
PRODUCT_DIR = Path("product")

app = FastAPI(
    title="Receipt Analyzer",
    version=__version__,
    description="Receipt validation data product: upload, classify, review and pay out receipts.",
)
_mock_calls: deque[dict[str, Any]] = deque(maxlen=200)


def service() -> ReceiptService:
    return default_service()


Service = Annotated[ReceiptService, Depends(service)]


class ReviewRequest(BaseModel):
    reviewer: str = Field(min_length=1)
    approve: bool
    eligible_amount: float | None = Field(default=None, ge=0)
    comment: str | None = None


class ActorRequest(BaseModel):
    actor: str = Field(min_length=1)
    comment: str | None = None


@app.exception_handler(InvalidTransitionError)
async def _invalid_transition(_: Any, exc: InvalidTransitionError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(ConcurrentUpdateError)
async def _concurrent(_: Any, exc: ConcurrentUpdateError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


# ---------------------------------------------------------------------- receipts


@app.post("/receipts", status_code=status.HTTP_200_OK)
async def submit_receipt(
    svc: Service,
    file: Annotated[UploadFile, File(description="PNG, JPEG, WebP or PDF")],
    policy_id: Annotated[str | None, Form()] = None,
    submitted_by: Annotated[str | None, Form()] = None,
    mode: Annotated[ProcessingMode, Form()] = ProcessingMode.SYNC,
) -> JSONResponse:
    content = await file.read()
    try:
        result = svc.submit(
            content,
            file.filename or "receipt",
            file.content_type,
            submitted_by=submitted_by,
            policy_id=policy_id or None,
            mode=mode,
            source="api",
        )
    except UnsupportedDocumentError as exc:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    body = {
        "receipt_id": result.receipt_id,
        "status": result.status.value,
        "decision": result.decision.model_dump(mode="json") if result.decision else None,
    }
    if mode is ProcessingMode.ASYNC:
        return JSONResponse(body, status_code=202, headers={"Location": f"/receipts/{result.receipt_id}"})
    return JSONResponse(body)


@app.get("/receipts")
def list_receipts(
    svc: Service,
    status_: Annotated[ReceiptStatus | None, Query(alias="status")] = None,
    submitted_by: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> list[dict[str, Any]]:
    return svc.repo.list_receipts(status=status_, submitted_by=submitted_by, limit=limit)


@app.get("/receipts/{receipt_id}")
def get_receipt(svc: Service, receipt_id: str) -> dict[str, Any]:
    view = svc.get(receipt_id)
    if view is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "receipt not found")
    return view.model_dump(mode="json")


@app.post("/receipts/{receipt_id}/review")
def review_receipt(svc: Service, receipt_id: str, request: ReviewRequest) -> dict[str, str]:
    try:
        result = svc.review(
            receipt_id,
            reviewer=request.reviewer,
            approve=request.approve,
            eligible_amount=request.eligible_amount,
            comment=request.comment,
        )
    except KeyError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "receipt not found") from exc
    except (InvalidTransitionError, ConcurrentUpdateError):
        raise  # → 409 via the exception handlers
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return {"receipt_id": receipt_id, "status": result.value}


@app.post("/receipts/{receipt_id}/appeal")
def appeal_receipt(svc: Service, receipt_id: str, request: ActorRequest) -> dict[str, str]:
    return {
        "receipt_id": receipt_id,
        "status": svc.appeal(receipt_id, actor=request.actor, comment=request.comment).value,
    }


@app.post("/receipts/{receipt_id}/reprocess")
def reprocess_receipt(svc: Service, receipt_id: str, request: ActorRequest) -> dict[str, str]:
    return {"receipt_id": receipt_id, "status": svc.reprocess(receipt_id, actor=request.actor).value}


# ---------------------------------------------------------------------- discovery port


def _yaml(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data


@app.get("/products")
def products() -> dict[str, Any]:
    """ODPS data product descriptor."""
    return _yaml(PRODUCT_DIR / "odps.yaml")


@app.get("/contracts")
def contracts() -> list[dict[str, Any]]:
    """ODCS data contracts of the output ports."""
    return [_yaml(p) for p in sorted((PRODUCT_DIR / "contracts").glob("*.yaml"))]


@app.get("/contracts/{contract_id}")
def contract(contract_id: str) -> dict[str, Any]:
    for item in contracts():
        if item.get("id") == contract_id:
            return item
    raise HTTPException(status.HTTP_404_NOT_FOUND, "contract not found")


@app.get("/policies")
def policies(svc: Service) -> dict[str, Any]:
    return svc.policies.model_dump(mode="json")


# ---------------------------------------------------------------------- observability port


@app.get("/quality")
def quality(svc: Service) -> dict[str, Any]:
    from .quality import run_checks

    results = run_checks(svc.repo.engine)
    return {
        "checked_at": datetime.now(UTC).isoformat(),
        "passed": all(r.ok or r.severity != "error" for r in results),
        "checks": [r.__dict__ for r in results],
    }


@app.get("/service-levels")
def service_levels(svc: Service) -> dict[str, Any]:
    """Current SLIs: backlog, review queue, action health and decision latency."""
    counts = svc.repo.status_counts()
    decided = sum(n for s, n in counts.items() if s != ReceiptStatus.IN_PROGRESS.value)
    automated = counts.get("auto_validated", 0) + counts.get("auto_rejected", 0)
    latency = svc.repo.engine.query(
        """
        SELECT percentile_approx(timestampdiff(SECOND, u.uploaded_at, e.created_at), 0.95) AS p95
        FROM bronze_receipt_uploads u
        JOIN ops_receipt_status_events e ON e.receipt_id = u.receipt_id AND e.from_status = 'in_progress'
        """
    )
    return {
        "status_counts": counts,
        "automation_rate": round(automated / decided, 4) if decided else None,
        "p95_seconds_to_decision": latency[0]["p95"] if latency else None,
        "action_runs": svc.repo.action_run_counts(),
        "stuck_in_progress": len(svc.repo.stuck_receipt_ids()),
    }


@app.get("/user-activities")
def user_activities(svc: Service, limit: Annotated[int, Query(ge=1, le=1000)] = 100) -> list[dict[str, Any]]:
    return svc.repo.user_activities(limit=limit)


# ---------------------------------------------------------------------- control port


@app.post("/pipelines/{name}/run")
def run_pipeline(svc: Service, name: str, dry_run: bool = False) -> dict[str, Any]:
    if name == "worker":
        return {"processed": svc.process_pending()}
    if name == "dispatch":
        from .actions import ActionDispatcher, load_actions

        report = ActionDispatcher(svc.repo, load_actions(get_settings().actions_file), dry_run=dry_run).run_once()
        return {"counts": dict(report.counts), "details": report.details}
    if name == "medallion":
        from .pipeline import build_layers

        return {"tables": [r.__dict__ for r in build_layers(svc.repo.engine)]}
    raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown pipeline; use worker, dispatch or medallion")


# ---------------------------------------------------------------------- local mock endpoints


@app.post("/mock/payout")
@app.post("/mock/notify")
def mock_endpoint(
    payload: dict[str, Any], idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None
) -> dict[str, Any]:
    """Stand-in for the payout system and notification service when running locally."""
    duplicate = any(c["idempotency_key"] == idempotency_key for c in _mock_calls if idempotency_key)
    _mock_calls.append({"idempotency_key": idempotency_key, "payload": payload})
    log.info("mock endpoint called for %s (%s)", payload.get("receipt_id"), payload.get("status"))
    return {"accepted": True, "duplicate": duplicate}


@app.get("/mock/calls")
def mock_calls() -> list[dict[str, Any]]:
    return list(_mock_calls)
