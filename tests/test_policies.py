from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from receipt_analyzer.policies import PolicyBook, load_policies

ROOT = Path(__file__).resolve().parents[1]


def test_shipped_policies_load() -> None:
    book = load_policies(ROOT / "config/policies.yaml")
    assert {
        "team-offsite-groceries",
        "office-fruit-and-coffee",
        "business-trip-hotel",
        "berlin-conference-2026",
    } <= set(book.ids())
    hotel = book.get("business-trip-hotel")
    assert hotel.max_amount_per_night == 180
    assert book.auto_limit(hotel) == 1000
    assert book.min_confidence(hotel) == 0.8


def test_unknown_policy() -> None:
    book = load_policies(ROOT / "config/policies.yaml")
    with pytest.raises(KeyError):
        book.get("nope")


@pytest.mark.parametrize(
    "policy",
    [
        {"id": "x", "name": "too short id", "receipt_types": ["HOTEL"]},
        {
            "id": "bad-range",
            "name": "n",
            "receipt_types": ["HOTEL"],
            "valid_from": "2026-02-01",
            "valid_to": "2026-01-01",
        },
        {"id": "typo", "name": "n", "receipt_types": ["HOTEL"], "max_nigths": 3},
        {"id": "bad-type", "name": "n", "receipt_types": ["SPACESHIP"]},
    ],
)
def test_invalid_policies(policy: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        PolicyBook.model_validate({"version": "1", "policies": [policy]})


def test_duplicate_ids() -> None:
    p = {"id": "same-id", "name": "n", "receipt_types": ["HOTEL"]}
    with pytest.raises(ValidationError):
        PolicyBook.model_validate(yaml.safe_load(yaml.safe_dump({"version": "1", "policies": [p, p]})))
