from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from receipt_analyzer import api
from receipt_analyzer.service import ReceiptService

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client(service: ReceiptService, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.chdir(ROOT)  # product/ descriptors are read relative to the repo root
    api.app.dependency_overrides[api.service] = lambda: service
    with TestClient(api.app) as c:
        yield c
    api.app.dependency_overrides.clear()


def upload(client: TestClient, samples_dir: Path, name: str, **form: str):  # type: ignore[no-untyped-def]
    path = samples_dir / name
    ctype = "application/pdf" if name.endswith(".pdf") else "image/png"
    return client.post("/receipts", files={"file": (name, path.read_bytes(), ctype)}, data=form)


def test_sync_submit_and_get(client: TestClient, samples_dir: Path) -> None:
    r = upload(client, samples_dir, "grocery-offsite-ok.png", policy_id="team-offsite-groceries", submitted_by="jana")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "auto_validated" and body["decision"]["eligible_amount"] == 19.6
    got = client.get(f"/receipts/{body['receipt_id']}").json()
    assert got["status"] == "auto_validated" and got["submitted_by"] == "jana"
    assert client.get("/receipts", params={"status": "auto_validated"}).json()[0]["receipt_id"] == body["receipt_id"]


def test_async_submit_returns_202(client: TestClient, samples_dir: Path) -> None:
    r = upload(client, samples_dir, "grocery-offsite-ok.png", mode="async")
    assert r.status_code == 202
    assert r.headers["Location"] == f"/receipts/{r.json()['receipt_id']}"
    assert r.json()["status"] == "in_progress"
    run = client.post("/pipelines/worker/run").json()
    assert run["processed"][0][1] == "auto_validated"


def test_review_flow_and_conflicts(client: TestClient, samples_dir: Path) -> None:
    rid = upload(client, samples_dir, "hotel-over-nightly-cap.pdf", policy_id="business-trip-hotel").json()[
        "receipt_id"
    ]
    r = client.post(f"/receipts/{rid}/review", json={"reviewer": "finance", "approve": True, "eligible_amount": 600})
    assert r.json()["status"] == "manual_validated"
    again = client.post(f"/receipts/{rid}/review", json={"reviewer": "finance", "approve": False})
    assert again.status_code == 409


def test_errors(client: TestClient) -> None:
    assert client.get("/receipts/nope").status_code == 404
    r = client.post("/receipts", files={"file": ("a.txt", b"hello", "text/plain")})
    assert r.status_code == 415
    assert client.post("/pipelines/nope/run").status_code == 404


def test_discovery_and_observability(client: TestClient, samples_dir: Path) -> None:
    upload(client, samples_dir, "grocery-offsite-ok.png", policy_id="team-offsite-groceries")
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/products").json()["id"] == "receipt-analyzer"
    contracts = client.get("/contracts").json()
    assert {c["id"] for c in contracts} >= {"receipt-decisions-v1", "receipt-uploads-v1"}
    assert client.get("/contracts/receipt-decisions-v1").json()["kind"] == "DataContract"
    assert client.get("/contracts/nope").status_code == 404
    assert len(client.get("/policies").json()["policies"]) == 5
    assert client.post("/pipelines/medallion/run").status_code == 200
    quality = client.get("/quality").json()
    assert quality["passed"] is True
    levels = client.get("/service-levels").json()
    assert levels["status_counts"] == {"auto_validated": 1} and levels["automation_rate"] == 1.0
    assert client.get("/user-activities").json()[0]["activity"] == "auto_validated"


def test_dispatch_dry_run_and_mock_endpoints(client: TestClient, samples_dir: Path) -> None:
    upload(client, samples_dir, "grocery-offsite-ok.png", policy_id="team-offsite-groceries")
    assert client.post("/pipelines/dispatch/run", params={"dry_run": True}).json()["counts"] == {"payout:dry_run": 1}
    r = client.post("/mock/payout", json={"receipt_id": "x"}, headers={"Idempotency-Key": "k1"})
    assert r.json() == {"accepted": True, "duplicate": False}
    r = client.post("/mock/payout", json={"receipt_id": "x"}, headers={"Idempotency-Key": "k1"})
    assert r.json()["duplicate"] is True
