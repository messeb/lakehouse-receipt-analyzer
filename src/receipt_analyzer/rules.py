"""Policy rules: turn an extraction into a decision.

The LLM only *reads* the receipt. Whether a receipt is valid for a purpose is decided here,
deterministically, so every outcome is explainable (finding codes), testable and versioned
(`RULES_VERSION` is stored with each decision).

Severity semantics:

* `reject`  -> the receipt is certainly not reimbursable for the policy -> `auto_rejected`
* `review`  -> a human must look at it                                   -> `manual_validation_needed`
* `info`    -> recorded only; nothing blocks automatic payout             -> `auto_validated`
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from .categorize import matches_keywords
from .models import (
    Decision,
    DecisionOutcome,
    ExtractionResult,
    Finding,
    ItemCategory,
    ItemEligibility,
    PolicyEvaluation,
    ReceiptExtraction,
    ReceiptType,
    Severity,
)
from .policies import Policy, PolicyBook

RULES_VERSION = "2026.12.1"

_ORDER = {
    DecisionOutcome.AUTO_VALIDATED: 0,
    DecisionOutcome.MANUAL_VALIDATION_NEEDED: 1,
    DecisionOutcome.AUTO_REJECTED: 2,
}


@dataclass(frozen=True)
class DecisionContext:
    """Facts from outside the receipt that the rules need."""

    submitted_on: date
    duplicate_file_of: str | None = None  # receipt_id with the identical file
    possible_duplicates: tuple[str, ...] = field(default_factory=tuple)  # same merchant, date and amount


def _outcome(findings: list[Finding]) -> DecisionOutcome:
    if any(f.severity is Severity.REJECT for f in findings):
        return DecisionOutcome.AUTO_REJECTED
    if any(f.severity is Severity.REVIEW for f in findings):
        return DecisionOutcome.MANUAL_VALIDATION_NEEDED
    return DecisionOutcome.AUTO_VALIDATED


def _money(value: float) -> float:
    return round(value + 0.0, 2)


def _in_range(day: date, policy: Policy) -> bool:
    return not (policy.valid_from and day < policy.valid_from) and not (policy.valid_to and day > policy.valid_to)


def _range_text(policy: Policy) -> str:
    return f"{policy.valid_from or '…'} to {policy.valid_to or '…'}"


# --------------------------------------------------------------------------------------
# individual checks; each appends findings
# --------------------------------------------------------------------------------------


def _check_extraction(ex: ReceiptExtraction, out: list[Finding]) -> bool:
    """Return False if nothing else can be checked."""
    if ex.result is ExtractionResult.NOT_A_RECEIPT:
        out.append(Finding(code="NOT_A_RECEIPT", severity=Severity.REJECT, message="The document is not a receipt."))
        return False
    if ex.result is not ExtractionResult.SUCCESS:
        out.append(
            Finding(
                code=f"EXTRACTION_{ex.result.value}",
                severity=Severity.REVIEW,
                message=f"The receipt could not be read automatically ({ex.result.value}).",
            )
        )
        return False
    return True


def _check_type(ex: ReceiptExtraction, policy: Policy, out: list[Finding]) -> None:
    if ex.receipt_type in policy.receipt_types:
        return
    if ex.receipt_type is ReceiptType.OTHER:
        out.append(
            Finding(code="TYPE_UNCLEAR", severity=Severity.REVIEW, message="The receipt type could not be determined.")
        )
        return
    allowed = ", ".join(t.value for t in policy.receipt_types)
    out.append(
        Finding(
            code="TYPE_NOT_COVERED",
            severity=Severity.REJECT,
            message=f"{ex.receipt_type.value} receipts are not covered by '{policy.name}' (allowed: {allowed}).",
        )
    )


def _check_time_range(
    ex: ReceiptExtraction, policy: Policy, book: PolicyBook, ctx: DecisionContext, out: list[Finding]
) -> None:
    is_stay = ReceiptType.HOTEL in policy.receipt_types and ex.receipt_type is ReceiptType.HOTEL
    if is_stay and ex.stay_start and ex.stay_end:
        if ex.stay_end < ex.stay_start:
            out.append(
                Finding(code="STAY_DATES_INVALID", severity=Severity.REVIEW, message="Check-out is before check-in.")
            )
            return
        # nights are stay_start .. stay_end - 1: the check-out day itself is not a night
        last_night = ex.stay_end - timedelta(days=1) if ex.stay_end > ex.stay_start else ex.stay_start
        start_ok, end_ok = _in_range(ex.stay_start, policy), _in_range(last_night, policy)
        if not start_ok and not end_ok:
            out.append(
                Finding(
                    code="OUTSIDE_TIME_RANGE",
                    severity=Severity.REJECT,
                    message=f"Stay {ex.stay_start} to {ex.stay_end} is outside {_range_text(policy)}.",
                )
            )
        elif not (start_ok and end_ok):
            out.append(
                Finding(
                    code="PARTIALLY_OUTSIDE_TIME_RANGE",
                    severity=Severity.REVIEW,
                    message=f"Stay {ex.stay_start} to {ex.stay_end} only partly overlaps {_range_text(policy)}.",
                )
            )
        reference_day = ex.stay_end
    else:
        if ex.purchase_date is None:
            out.append(Finding(code="DATE_MISSING", severity=Severity.REVIEW, message="No purchase date found."))
            return
        if not _in_range(ex.purchase_date, policy):
            out.append(
                Finding(
                    code="OUTSIDE_TIME_RANGE",
                    severity=Severity.REJECT,
                    message=f"Purchase date {ex.purchase_date} is outside {_range_text(policy)}.",
                )
            )
        reference_day = ex.purchase_date

    if reference_day > ctx.submitted_on:
        out.append(
            Finding(
                code="DATE_IN_FUTURE",
                severity=Severity.REVIEW,
                message=f"Receipt date {reference_day} is in the future.",
            )
        )
    max_age = book.max_age_days(policy)
    if max_age is not None and (ctx.submitted_on - reference_day).days > max_age:
        out.append(
            Finding(
                code="SUBMITTED_TOO_LATE",
                severity=Severity.REJECT,
                message=f"Submitted {(ctx.submitted_on - reference_day).days} days after the receipt date (max {max_age}).",
            )
        )


def _item_eligibility(ex: ReceiptExtraction, policy: Policy, book: PolicyBook) -> list[ItemEligibility]:
    ignored = book.ignored(policy)
    result: list[ItemEligibility] = []
    for idx, item in enumerate(ex.items):
        eligible, reason = True, None
        if item.category in policy.blocked_categories:
            eligible, reason = False, f"{item.category.value} is excluded by the policy"
        elif item.category in ignored:
            eligible, reason = False, f"{item.category.value} is not reimbursed"
        elif policy.allowed_keywords is not None and not matches_keywords(item.description, policy.allowed_keywords):
            eligible, reason = False, "not on the list of allowed products"
        elif policy.allowed_categories is not None and item.category not in policy.allowed_categories:
            eligible, reason = False, f"{item.category.value} is not an allowed category"
        result.append(
            ItemEligibility(
                index=idx,
                description=item.description,
                category=item.category,
                total_price=item.total_price,
                eligible=eligible,
                reason=reason,
            )
        )
    return result


def _check_items(ex: ReceiptExtraction, policy: Policy, items: list[ItemEligibility], out: list[Finding]) -> float:
    """Return the eligible amount."""
    if not items:
        if policy.allowed_categories is not None or policy.allowed_keywords is not None:
            out.append(Finding(code="NO_ITEMS", severity=Severity.REVIEW, message="No line items found to check."))
            return 0.0
        return _money(ex.total_amount or 0.0)

    eligible = _money(sum(i.total_price for i in items if i.eligible))
    excluded = [i for i in items if not i.eligible and i.total_price > 0]
    blocked = [i for i in excluded if i.category in policy.blocked_categories]
    unclear = [i for i in items if i.eligible and i.category is ItemCategory.OTHER]

    if eligible <= 0:
        out.append(
            Finding(code="NO_ELIGIBLE_ITEMS", severity=Severity.REJECT, message="None of the items is reimbursable.")
        )
        return 0.0
    if excluded:
        names = ", ".join(i.description for i in excluded[:5]) + (" …" if len(excluded) > 5 else "")
        severity = Severity.INFO if policy.allow_partial_payout else Severity.REVIEW
        out.append(
            Finding(
                code="ITEMS_EXCLUDED",
                severity=severity,
                message=f"{len(excluded)} item(s) not reimbursed ({names}); payout reduced to {eligible:.2f}.",
            )
        )
    if blocked and not policy.allow_partial_payout:
        out.append(Finding(code="BLOCKED_ITEMS", severity=Severity.REVIEW, message="Receipt contains blocked items."))
    if unclear:
        out.append(
            Finding(
                code="UNCLASSIFIED_ITEMS",
                severity=Severity.REVIEW,
                message=f"{len(unclear)} item(s) could not be classified.",
            )
        )
    return eligible


def _check_hotel(ex: ReceiptExtraction, policy: Policy, eligible: float, out: list[Finding]) -> None:
    if ReceiptType.HOTEL not in policy.receipt_types or ex.receipt_type is not ReceiptType.HOTEL:
        return
    nights = ex.nights
    if nights is None:
        severity = Severity.REVIEW if (policy.require_stay_dates or policy.max_amount_per_night) else Severity.INFO
        out.append(Finding(code="STAY_DATES_MISSING", severity=severity, message="Check-in/check-out dates not found."))
        return
    if nights == 0:
        out.append(Finding(code="ZERO_NIGHTS", severity=Severity.REVIEW, message="Stay has zero nights."))
        return
    if policy.max_nights is not None and nights > policy.max_nights:
        out.append(
            Finding(
                code="TOO_MANY_NIGHTS",
                severity=Severity.REVIEW,
                message=f"{nights} nights exceed the maximum of {policy.max_nights}.",
            )
        )
    if policy.max_amount_per_night is not None:
        accommodation = sum(i.total_price for i in ex.items if i.category is ItemCategory.ACCOMMODATION) or eligible
        per_night = accommodation / nights
        if per_night > policy.max_amount_per_night:
            out.append(
                Finding(
                    code="OVER_NIGHTLY_CAP",
                    severity=Severity.REVIEW,
                    message=f"{per_night:.2f} per night exceeds the cap of {policy.max_amount_per_night:.2f}.",
                )
            )


def _check_amounts(
    ex: ReceiptExtraction, policy: Policy, book: PolicyBook, eligible: float, out: list[Finding]
) -> None:
    currency = book.currency(policy)
    if ex.currency and ex.currency.upper() != currency:
        out.append(
            Finding(
                code="CURRENCY_MISMATCH",
                severity=Severity.REVIEW,
                message=f"Receipt is in {ex.currency}, the policy pays in {currency}.",
            )
        )
    if ex.total_amount is None:
        out.append(Finding(code="TOTAL_MISSING", severity=Severity.REVIEW, message="No total amount found."))
    elif ex.items:
        diff = abs(ex.items_total - ex.total_amount)
        tolerance = max(book.defaults.total_tolerance_abs, abs(ex.total_amount) * book.defaults.total_tolerance_rel)
        if diff > tolerance:
            out.append(
                Finding(
                    code="TOTAL_MISMATCH",
                    severity=Severity.REVIEW,
                    message=f"Items add up to {ex.items_total:.2f} but the total is {ex.total_amount:.2f}.",
                )
            )
    limit = book.auto_limit(policy)
    if eligible > limit:
        out.append(
            Finding(
                code="ABOVE_AUTO_APPROVAL_LIMIT",
                severity=Severity.REVIEW,
                message=f"Eligible amount {eligible:.2f} is above the automatic approval limit of {limit:.2f}.",
            )
        )


def _check_confidence(ex: ReceiptExtraction, policy: Policy, book: PolicyBook, out: list[Finding]) -> None:
    threshold = book.min_confidence(policy)
    if ex.confidence < threshold:
        out.append(
            Finding(
                code="LOW_CONFIDENCE",
                severity=Severity.REVIEW,
                message=f"Extraction confidence {ex.confidence:.2f} is below {threshold:.2f}.",
            )
        )


def _check_duplicates(ctx: DecisionContext, out: list[Finding]) -> None:
    if ctx.duplicate_file_of:
        out.append(
            Finding(
                code="DUPLICATE_FILE",
                severity=Severity.REJECT,
                message=f"The same file was already submitted as {ctx.duplicate_file_of}.",
            )
        )
    elif ctx.possible_duplicates:
        out.append(
            Finding(
                code="POSSIBLE_DUPLICATE",
                severity=Severity.REVIEW,
                message=f"Same merchant, date and amount as {', '.join(ctx.possible_duplicates[:3])}.",
            )
        )


# --------------------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------------------


def evaluate(ex: ReceiptExtraction, policy: Policy, book: PolicyBook, ctx: DecisionContext) -> PolicyEvaluation:
    """Check one receipt against one policy."""
    findings: list[Finding] = []
    items: list[ItemEligibility] = []
    eligible = 0.0
    if _check_extraction(ex, findings):
        _check_type(ex, policy, findings)
        if policy.check_dates:
            _check_time_range(ex, policy, book, ctx, findings)
        items = _item_eligibility(ex, policy, book)
        eligible = _check_items(ex, policy, items, findings)
        _check_hotel(ex, policy, eligible, findings)
        _check_amounts(ex, policy, book, eligible, findings)
        _check_confidence(ex, policy, book, findings)
    _check_duplicates(ctx, findings)
    outcome = _outcome(findings)
    return PolicyEvaluation(
        policy_id=policy.id,
        policy_name=policy.name,
        outcome=outcome,
        findings=findings,
        eligible_amount=eligible if outcome is not DecisionOutcome.AUTO_REJECTED else 0.0,
        items=items,
    )


def _best_match(evaluations: list[PolicyEvaluation], book: PolicyBook) -> PolicyEvaluation | None:
    """Best outcome first, then the highest payout. The default policy is a fallback: it is used only
    when it beats every other policy, i.e. when none of them accepts the receipt."""
    default_id = book.default_policy.id if book.default_policy else None
    candidates = [e for e in evaluations if not any(f.code == "TYPE_NOT_COVERED" for f in e.findings)]
    specific = [e for e in candidates if e.policy_id != default_id]
    best = min(specific, key=lambda e: (_ORDER[e.outcome], -e.eligible_amount), default=None)
    fallback = next((e for e in candidates if e.policy_id == default_id), None)
    if fallback is not None and (best is None or _ORDER[fallback.outcome] < _ORDER[best.outcome]):
        return fallback
    return best


def _with_default_note(chosen: PolicyEvaluation, book: PolicyBook, requested: str | None) -> list[Finding]:
    default = book.default_policy
    if requested is not None or default is None or chosen.policy_id != default.id:
        return chosen.findings
    note = Finding(
        code="DEFAULT_POLICY",
        severity=Severity.INFO,
        message=f"No specific policy accepts this receipt; decided by the default policy {default.name!r}.",
    )
    return [*chosen.findings, note]


def decide(
    receipt_id: str,
    ex: ReceiptExtraction,
    book: PolicyBook,
    ctx: DecisionContext,
    policy_id: str | None = None,
) -> Decision:
    """Evaluate every policy, then decide on the requested one (or the best match if none was given)."""
    evaluations = [evaluate(ex, p, book, ctx) for p in book.policies]
    chosen: PolicyEvaluation | None
    if policy_id is not None:
        requested = book.get(policy_id).id
        chosen = next(e for e in evaluations if e.policy_id == requested)
    elif ex.result is not ExtractionResult.SUCCESS:
        chosen = None  # nothing to match on; the extraction findings decide alone
    else:
        chosen = _best_match(evaluations, book)

    if chosen is None:
        findings = list(evaluations[0].findings) if evaluations and ex.result is not ExtractionResult.SUCCESS else []
        if not findings:
            findings = [
                Finding(
                    code="NO_MATCHING_POLICY",
                    severity=Severity.REJECT,
                    message=f"No policy covers {ex.receipt_type.value} receipts.",
                )
            ]
        outcome, eligible, chosen_id = _outcome(findings), 0.0, None
    else:
        findings, outcome, eligible, chosen_id = (
            _with_default_note(chosen, book, policy_id),
            chosen.outcome,
            chosen.eligible_amount,
            chosen.policy_id,
        )

    return Decision(
        receipt_id=receipt_id,
        policy_id=chosen_id,
        outcome=outcome,
        findings=findings,
        claimed_amount=ex.total_amount,
        eligible_amount=eligible,
        currency=ex.currency,
        evaluations=evaluations,
        rules_version=RULES_VERSION,
        decided_at=datetime.now(UTC),
    )
