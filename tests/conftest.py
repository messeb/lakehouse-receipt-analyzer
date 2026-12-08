from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from receipt_analyzer.models import (
    ExtractionResult,
    ItemCategory,
    LineItem,
    ReceiptExtraction,
    ReceiptType,
    Retailer,
)
from receipt_analyzer.policies import PolicyBook, load_policies
from receipt_analyzer.runtime import build_service
from receipt_analyzer.samples import write_samples
from receipt_analyzer.service import ReceiptService
from receipt_analyzer.settings import AsyncTrigger, Settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def samples_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("samples")
    write_samples(out)
    return out


@pytest.fixture(scope="session")
def book() -> PolicyBook:
    return load_policies(ROOT / "config/policies.yaml")


def make_settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "data_dir": tmp_path / "data",
        "policies_file": ROOT / "config/policies.yaml",
        "actions_file": ROOT / "config/actions.yaml",
        "async_trigger": AsyncTrigger.WORKER,
        "extractor": "fixture",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def service(settings: Settings) -> ReceiptService:
    return build_service(settings)


def grocery(
    *items: tuple[str, float, ItemCategory],
    day: date = date(2026, 12, 5),
    total: float | None = None,
    confidence: float = 0.95,
    rtype: ReceiptType = ReceiptType.GROCERY,
    stay: tuple[date, date] | None = None,
    currency: str = "EUR",
) -> ReceiptExtraction:
    line_items = [LineItem(description=d, quantity=1, unit_price=p, total_price=p, category=c) for d, p, c in items]
    return ReceiptExtraction(
        result=ExtractionResult.SUCCESS,
        receipt_type=rtype,
        retailer=Retailer(name="Testmarkt", address=None, zip_code=None, city="Köln", country="DE", vat_id=None),
        purchase_date=day,
        stay_start=stay[0] if stay else None,
        stay_end=stay[1] if stay else None,
        currency=currency,
        total_amount=round(sum(i.total_price for i in line_items), 2) if total is None else total,
        items=line_items,
        confidence=confidence,
        notes=None,
    )
