"""Domain models shared by the extractor, the rules engine, storage and the UIs.

`ReceiptExtraction` is also the JSON schema the LLM must answer with (structured outputs),
so every field is required and nullable instead of optional: strict JSON schema mode in
OpenAI-compatible APIs (OpenAI, Azure, Databricks Model Serving) requires that.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ReceiptStatus(StrEnum):
    """Workflow status of a receipt. See `receipt_analyzer.status` for the allowed transitions."""

    IN_PROGRESS = "in_progress"
    AUTO_VALIDATED = "auto_validated"
    MANUAL_VALIDATION_NEEDED = "manual_validation_needed"
    MANUAL_VALIDATED = "manual_validated"
    AUTO_REJECTED = "auto_rejected"
    MANUAL_REJECTED = "manual_rejected"


class ExtractionResult(StrEnum):
    SUCCESS = "SUCCESS"
    NOT_PARSABLE = "NOT_PARSABLE"
    NOT_A_RECEIPT = "NOT_A_RECEIPT"
    UNKNOWN_ERROR = "UNKNOWN_ERROR"


class ReceiptType(StrEnum):
    GROCERY = "GROCERY"
    HOTEL = "HOTEL"
    RESTAURANT = "RESTAURANT"
    TRANSPORT = "TRANSPORT"
    OTHER = "OTHER"


class ItemCategory(StrEnum):
    # groceries
    FRUIT_VEGETABLES = "FRUIT_VEGETABLES"
    BAKERY = "BAKERY"
    DAIRY = "DAIRY"
    MEAT_FISH = "MEAT_FISH"
    PANTRY = "PANTRY"
    SNACKS_SWEETS = "SNACKS_SWEETS"
    COFFEE_TEA = "COFFEE_TEA"
    BEVERAGE_NON_ALCOHOLIC = "BEVERAGE_NON_ALCOHOLIC"
    ALCOHOL = "ALCOHOL"
    TOBACCO = "TOBACCO"
    DEPOSIT = "DEPOSIT"
    HOUSEHOLD = "HOUSEHOLD"
    PERSONAL_CARE = "PERSONAL_CARE"
    # hotel
    ACCOMMODATION = "ACCOMMODATION"
    BREAKFAST = "BREAKFAST"
    CITY_TAX = "CITY_TAX"
    MINIBAR = "MINIBAR"
    PARKING = "PARKING"
    # other
    MEAL = "MEAL"
    TRANSPORT = "TRANSPORT"
    SERVICE_FEE = "SERVICE_FEE"
    TIP = "TIP"
    DISCOUNT = "DISCOUNT"
    OTHER = "OTHER"


class DecisionOutcome(StrEnum):
    """What the automated classification decided. Maps 1:1 to the first non-progress status."""

    AUTO_VALIDATED = "auto_validated"
    MANUAL_VALIDATION_NEEDED = "manual_validation_needed"
    AUTO_REJECTED = "auto_rejected"

    @property
    def status(self) -> ReceiptStatus:
        return ReceiptStatus(self.value)


class ProcessingMode(StrEnum):
    SYNC = "sync"
    ASYNC = "async"


# --------------------------------------------------------------------------------------
# LLM-facing extraction schema
# --------------------------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=False)


class Retailer(_Strict):
    name: str | None = Field(description="Merchant, shop or hotel name as printed")
    address: str | None = Field(description="Street and house number")
    zip_code: str | None = Field(description="Postal code")
    city: str | None
    country: str | None = Field(description="ISO 3166-1 alpha-2 country code if known, e.g. DE")
    vat_id: str | None = Field(description="VAT/tax id printed on the receipt, if any")


class LineItem(_Strict):
    description: str = Field(description="Item text exactly as printed, sub-lines appended")
    quantity: float = Field(description="Count or weight; 1 if not printed")
    unit_price: float | None = Field(description="Price per unit, if printed")
    total_price: float = Field(description="Line total; negative for discounts and deposit returns")
    category: ItemCategory = Field(description="Best matching item category")


class ReceiptExtraction(_Strict):
    """Structured content of one receipt as returned by an extractor."""

    result: ExtractionResult = Field(description="SUCCESS, NOT_PARSABLE, NOT_A_RECEIPT or UNKNOWN_ERROR")
    receipt_type: ReceiptType = Field(description="GROCERY, HOTEL, RESTAURANT, TRANSPORT or OTHER")
    retailer: Retailer | None
    purchase_date: date | None = Field(description="Date of purchase or invoice date, ISO 8601 (YYYY-MM-DD)")
    stay_start: date | None = Field(description="Hotel check-in date, ISO 8601; null if not a hotel invoice")
    stay_end: date | None = Field(description="Hotel check-out date, ISO 8601; null if not a hotel invoice")
    currency: str | None = Field(description="ISO 4217 currency code, e.g. EUR")
    total_amount: float | None = Field(description="Grand total actually paid")
    items: list[LineItem]
    confidence: float = Field(ge=0.0, le=1.0, description="Your confidence (0..1) that all fields are correct")
    notes: str | None = Field(description="Short remark on anything unreadable or suspicious")

    @property
    def nights(self) -> int | None:
        if self.stay_start and self.stay_end:
            return max((self.stay_end - self.stay_start).days, 0)
        return None

    @property
    def items_total(self) -> float:
        return round(sum(i.total_price for i in self.items), 2)

    @classmethod
    def empty(cls, result: ExtractionResult, notes: str | None = None) -> ReceiptExtraction:
        return cls(
            result=result,
            receipt_type=ReceiptType.OTHER,
            retailer=None,
            purchase_date=None,
            stay_start=None,
            stay_end=None,
            currency=None,
            total_amount=None,
            items=[],
            confidence=0.0,
            notes=notes,
        )


class ExtractionRun(BaseModel):
    """One execution of an extractor, with the telemetry stored in bronze."""

    extraction: ReceiptExtraction
    extractor: str
    model: str | None = None
    prompt_version: str | None = None
    raw_response: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int | None = None
    error: str | None = None


# --------------------------------------------------------------------------------------
# Decisions
# --------------------------------------------------------------------------------------


class Severity(StrEnum):
    INFO = "info"
    REVIEW = "review"
    REJECT = "reject"


class Finding(BaseModel):
    code: str
    severity: Severity
    message: str


class ItemEligibility(BaseModel):
    index: int
    description: str
    category: ItemCategory
    total_price: float
    eligible: bool
    reason: str | None = None


class PolicyEvaluation(BaseModel):
    """Result of checking one receipt against one policy."""

    policy_id: str
    policy_name: str
    outcome: DecisionOutcome
    findings: list[Finding]
    eligible_amount: float
    items: list[ItemEligibility] = Field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return self.outcome is DecisionOutcome.AUTO_VALIDATED


class Decision(BaseModel):
    """The decision for the policy the receipt was submitted for (or the best auto-matched one)."""

    receipt_id: str
    policy_id: str | None
    outcome: DecisionOutcome
    findings: list[Finding]
    claimed_amount: float | None
    eligible_amount: float
    currency: str | None
    evaluations: list[PolicyEvaluation]
    rules_version: str
    decided_at: datetime

    @property
    def reasons(self) -> list[str]:
        return [f.message for f in self.findings if f.severity is not Severity.INFO]


class ReceiptView(BaseModel):
    """Read model for one receipt: what the UIs and the API return."""

    receipt_id: str
    status: ReceiptStatus
    version: int
    submitted_by: str | None
    policy_id: str | None
    file_name: str
    file_uri: str
    content_type: str
    processing_mode: ProcessingMode
    uploaded_at: datetime
    updated_at: datetime
    extraction: ReceiptExtraction | None = None
    extraction_meta: dict[str, Any] = Field(default_factory=dict)
    decision: dict[str, Any] | None = None
    events: list[dict[str, Any]] = Field(default_factory=list)
    action_runs: list[dict[str, Any]] = Field(default_factory=list)
