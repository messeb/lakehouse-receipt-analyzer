"""Reimbursement policies: which receipts are valid for which purpose.

A policy combines the three dimensions the product classifies on:

* **time range**: `valid_from` / `valid_to` (purchase or stay dates) and `max_age_days`
* **specific groceries**: `allowed_categories`, `allowed_keywords`, `blocked_categories`
* **hotels**: `receipt_types: [HOTEL]` plus nightly cap and maximum nights

One policy may be the `default`: a fallback that auto-detect uses only when no other policy
accepts the receipt.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .models import ItemCategory, ReceiptType


class Defaults(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: str = "EUR"
    min_confidence: float = 0.8
    auto_approve_max_amount: float = 150.0
    total_tolerance_abs: float = 0.05
    total_tolerance_rel: float = 0.01
    max_age_days: int | None = 90
    ignore_categories: list[ItemCategory] = Field(default_factory=lambda: [ItemCategory.DEPOSIT, ItemCategory.DISCOUNT])


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    name: str
    description: str = ""
    receipt_types: list[ReceiptType]
    valid_from: date | None = None
    valid_to: date | None = None
    max_age_days: int | None = None
    check_dates: bool = True  # false: no time range, receipt age or future-date checks at all

    # fallback: auto-detect uses this policy only when no other policy accepts the receipt
    default: bool = False

    # item rules (groceries)
    allowed_categories: list[ItemCategory] | None = None
    allowed_keywords: list[str] | None = None
    blocked_categories: list[ItemCategory] = Field(default_factory=list)
    ignore_categories: list[ItemCategory] | None = None
    allow_partial_payout: bool = True

    # hotel rules
    max_amount_per_night: float | None = None
    max_nights: int | None = None
    require_stay_dates: bool = False

    # money
    currency: str | None = None
    auto_approve_max_amount: float | None = None
    min_confidence: float | None = None

    @model_validator(mode="after")
    def _check_range(self) -> Self:
        if self.valid_from and self.valid_to and self.valid_from > self.valid_to:
            raise ValueError(f"policy {self.id}: valid_from is after valid_to")
        if self.allowed_keywords is not None:
            self.allowed_keywords = [k.strip().lower() for k in self.allowed_keywords if k.strip()]
        return self


class PolicyBook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    defaults: Defaults = Field(default_factory=Defaults)
    policies: list[Policy]

    @model_validator(mode="after")
    def _unique_ids(self) -> Self:
        ids = [p.id for p in self.policies]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"duplicate policy ids: {duplicates}")
        defaults = [p.id for p in self.policies if p.default]
        if len(defaults) > 1:
            raise ValueError(f"only one policy can be the default, found {defaults}")
        return self

    @property
    def default_policy(self) -> Policy | None:
        return next((p for p in self.policies if p.default), None)

    def get(self, policy_id: str) -> Policy:
        for policy in self.policies:
            if policy.id == policy_id:
                return policy
        raise KeyError(f"unknown policy {policy_id!r}; known: {[p.id for p in self.policies]}")

    def ids(self) -> list[str]:
        return [p.id for p in self.policies]

    # effective settings: policy value, falling back to the defaults
    def currency(self, policy: Policy) -> str:
        return policy.currency or self.defaults.currency

    def auto_limit(self, policy: Policy) -> float:
        return policy.auto_approve_max_amount or self.defaults.auto_approve_max_amount

    def min_confidence(self, policy: Policy) -> float:
        return policy.min_confidence if policy.min_confidence is not None else self.defaults.min_confidence

    def max_age_days(self, policy: Policy) -> int | None:
        return policy.max_age_days if policy.max_age_days is not None else self.defaults.max_age_days

    def ignored(self, policy: Policy) -> set[ItemCategory]:
        return set(
            policy.ignore_categories if policy.ignore_categories is not None else self.defaults.ignore_categories
        )


def load_policies(path: str | Path) -> PolicyBook:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return PolicyBook.model_validate(data)
