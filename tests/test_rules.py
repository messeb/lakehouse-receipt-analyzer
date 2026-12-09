from datetime import date

import pytest

from receipt_analyzer.models import DecisionOutcome as O
from receipt_analyzer.models import ExtractionResult, ReceiptExtraction, ReceiptType
from receipt_analyzer.models import ItemCategory as C
from receipt_analyzer.policies import PolicyBook
from receipt_analyzer.rules import RULES_VERSION, DecisionContext, decide, evaluate
from tests.conftest import grocery

CTX = DecisionContext(submitted_on=date(2026, 12, 8))


def codes(decision_or_eval: object) -> set[str]:
    return {f.code for f in decision_or_eval.findings}  # type: ignore[attr-defined]


# ------------------------------------------------------------------ time range


def test_inside_time_range_auto_validated(book: PolicyBook) -> None:
    d = decide("r", grocery(("Bananen", 2.0, C.FRUIT_VEGETABLES)), book, CTX, "team-offsite-groceries")
    assert d.outcome is O.AUTO_VALIDATED
    assert d.eligible_amount == 2.0
    assert d.rules_version == RULES_VERSION


def test_outside_time_range_rejected(book: PolicyBook) -> None:
    ex = grocery(("Bananen", 2.0, C.FRUIT_VEGETABLES), day=date(2026, 11, 30))
    d = decide("r", ex, book, CTX, "team-offsite-groceries")
    assert d.outcome is O.AUTO_REJECTED
    assert "OUTSIDE_TIME_RANGE" in codes(d)
    assert d.eligible_amount == 0


def test_missing_date_needs_review(book: PolicyBook) -> None:
    ex = grocery(("Bananen", 2.0, C.FRUIT_VEGETABLES)).model_copy(update={"purchase_date": None})
    assert decide("r", ex, book, CTX, "team-offsite-groceries").outcome is O.MANUAL_VALIDATION_NEEDED


def test_future_date_needs_review(book: PolicyBook) -> None:
    ex = grocery(("Bananen", 2.0, C.FRUIT_VEGETABLES), day=date(2026, 12, 20))
    d = decide("r", ex, book, CTX, "team-offsite-groceries")
    assert "DATE_IN_FUTURE" in codes(d)
    assert d.outcome is O.MANUAL_VALIDATION_NEEDED


def test_submitted_too_late(book: PolicyBook) -> None:
    ex = grocery(("Kaffee", 8.0, C.COFFEE_TEA), day=date(2026, 3, 1))
    d = decide("r", ex, book, CTX, "office-fruit-and-coffee")
    assert d.outcome is O.AUTO_REJECTED
    assert "SUBMITTED_TOO_LATE" in codes(d)


# ------------------------------------------------------------------ groceries


def test_blocked_items_partial_payout(book: PolicyBook) -> None:
    ex = grocery(("Wasser", 3.0, C.BEVERAGE_NON_ALCOHOLIC), ("Bier", 5.0, C.ALCOHOL), ("Pfand", 0.5, C.DEPOSIT))
    d = decide("r", ex, book, CTX, "team-offsite-groceries")
    assert d.outcome is O.AUTO_VALIDATED  # allow_partial_payout: true
    assert d.eligible_amount == 3.0
    assert "ITEMS_EXCLUDED" in codes(d)


def test_only_blocked_items_rejected(book: PolicyBook) -> None:
    ex = grocery(("Bier", 5.0, C.ALCOHOL), ("Zigaretten", 8.0, C.TOBACCO))
    d = decide("r", ex, book, CTX, "team-offsite-groceries")
    assert d.outcome is O.AUTO_REJECTED
    assert "NO_ELIGIBLE_ITEMS" in codes(d)


def test_keyword_allowlist_without_partial_payout(book: PolicyBook) -> None:
    ex = grocery(("Bio Äpfel", 3.0, C.FRUIT_VEGETABLES), ("Schokolade", 2.0, C.SNACKS_SWEETS))
    ev = evaluate(ex, book.get("office-fruit-and-coffee"), book, CTX)
    assert ev.outcome is O.MANUAL_VALIDATION_NEEDED
    assert [i.eligible for i in ev.items] == [True, False]
    assert ev.eligible_amount == 3.0


def test_unclassified_item_needs_review(book: PolicyBook) -> None:
    policy = book.get("berlin-conference-2026")  # no category allowlist → OTHER items stay eligible
    ex = grocery(("Mystery", 9.0, C.OTHER), rtype=ReceiptType.RESTAURANT, day=date(2026, 11, 18))
    assert "UNCLASSIFIED_ITEMS" in codes(evaluate(ex, policy, book, CTX))


def test_total_mismatch_needs_review(book: PolicyBook) -> None:
    ex = grocery(("Bananen", 2.0, C.FRUIT_VEGETABLES), total=12.0)
    d = decide("r", ex, book, CTX, "team-offsite-groceries")
    assert "TOTAL_MISMATCH" in codes(d)
    assert d.outcome is O.MANUAL_VALIDATION_NEEDED


def test_above_auto_limit_needs_review(book: PolicyBook) -> None:
    ex = grocery(("Kaffee Großpackung", 120.0, C.COFFEE_TEA))
    assert "ABOVE_AUTO_APPROVAL_LIMIT" in codes(decide("r", ex, book, CTX, "team-offsite-groceries"))


def test_currency_mismatch(book: PolicyBook) -> None:
    ex = grocery(("Bananen", 2.0, C.FRUIT_VEGETABLES), currency="CHF")
    assert "CURRENCY_MISMATCH" in codes(decide("r", ex, book, CTX, "team-offsite-groceries"))


# ------------------------------------------------------------------ hotels


def hotel(nightly: float, stay: tuple[date, date] | None, *extra: tuple[str, float, C]) -> ReceiptExtraction:
    nights = (stay[1] - stay[0]).days if stay else 1
    return grocery(
        ("Übernachtung", nightly * nights, C.ACCOMMODATION),
        *extra,
        rtype=ReceiptType.HOTEL,
        day=stay[1] if stay else date(2026, 12, 2),
        stay=stay,
    )


def test_hotel_ok_minibar_excluded(book: PolicyBook) -> None:
    ex = hotel(
        120, (date(2026, 11, 2), date(2026, 11, 4)), ("Minibar", 9.0, C.MINIBAR), ("Frühstück", 20.0, C.BREAKFAST)
    )
    d = decide("r", ex, book, CTX, "business-trip-hotel")
    assert d.outcome is O.AUTO_VALIDATED
    assert d.eligible_amount == 260.0


def test_hotel_over_nightly_cap(book: PolicyBook) -> None:
    d = decide("r", hotel(250, (date(2026, 11, 2), date(2026, 11, 4))), book, CTX, "business-trip-hotel")
    assert d.outcome is O.MANUAL_VALIDATION_NEEDED
    assert "OVER_NIGHTLY_CAP" in codes(d)


def test_hotel_missing_stay_dates(book: PolicyBook) -> None:
    d = decide("r", hotel(100, None), book, CTX, "business-trip-hotel")
    assert "STAY_DATES_MISSING" in codes(d)
    assert d.outcome is O.MANUAL_VALIDATION_NEEDED


def test_hotel_too_many_nights(book: PolicyBook) -> None:
    ex = hotel(100, (date(2026, 10, 1), date(2026, 10, 20)))
    assert "TOO_MANY_NIGHTS" in codes(evaluate(ex, book.get("business-trip-hotel"), book, CTX))


@pytest.mark.parametrize(
    ("stay", "expected"),
    [
        ((date(2026, 11, 16), date(2026, 11, 21)), set()),  # last night 20th is inside, checkout 21st is fine
        ((date(2026, 11, 14), date(2026, 11, 17)), {"PARTIALLY_OUTSIDE_TIME_RANGE"}),
        ((date(2026, 11, 1), date(2026, 11, 3)), {"OUTSIDE_TIME_RANGE"}),
    ],
)
def test_hotel_stay_vs_event_window(book: PolicyBook, stay: tuple[date, date], expected: set[str]) -> None:
    ev = evaluate(hotel(150, stay), book.get("berlin-conference-2026"), book, CTX)
    assert codes(ev) & {"OUTSIDE_TIME_RANGE", "PARTIALLY_OUTSIDE_TIME_RANGE"} == expected


def test_type_not_covered(book: PolicyBook) -> None:
    d = decide("r", hotel(100, (date(2026, 12, 1), date(2026, 12, 2))), book, CTX, "team-offsite-groceries")
    assert d.outcome is O.AUTO_REJECTED
    assert "TYPE_NOT_COVERED" in codes(d)


# ------------------------------------------------------------------ extraction, confidence, duplicates, auto-match


def test_not_a_receipt(book: PolicyBook) -> None:
    d = decide("r", ReceiptExtraction.empty(ExtractionResult.NOT_A_RECEIPT), book, CTX)
    assert d.outcome is O.AUTO_REJECTED
    assert d.policy_id is None
    assert codes(d) == {"NOT_A_RECEIPT"}


def test_not_parsable_needs_review(book: PolicyBook) -> None:
    d = decide("r", ReceiptExtraction.empty(ExtractionResult.NOT_PARSABLE), book, CTX, "business-trip-hotel")
    assert d.outcome is O.MANUAL_VALIDATION_NEEDED


def test_low_confidence(book: PolicyBook) -> None:
    ex = grocery(("Bananen", 2.0, C.FRUIT_VEGETABLES), confidence=0.4)
    assert "LOW_CONFIDENCE" in codes(decide("r", ex, book, CTX, "team-offsite-groceries"))


def test_duplicate_file_rejected(book: PolicyBook) -> None:
    ctx = DecisionContext(submitted_on=date(2026, 12, 8), duplicate_file_of="other-id")
    d = decide("r", grocery(("Bananen", 2.0, C.FRUIT_VEGETABLES)), book, ctx, "team-offsite-groceries")
    assert d.outcome is O.AUTO_REJECTED
    assert "DUPLICATE_FILE" in codes(d)


def test_possible_duplicate_needs_review(book: PolicyBook) -> None:
    ctx = DecisionContext(submitted_on=date(2026, 12, 8), possible_duplicates=("a",))
    d = decide("r", grocery(("Bananen", 2.0, C.FRUIT_VEGETABLES)), book, ctx, "team-offsite-groceries")
    assert d.outcome is O.MANUAL_VALIDATION_NEEDED


def test_auto_match_picks_best_policy(book: PolicyBook) -> None:
    # groceries in December: valid for the offsite (all food) and partly for office fruit & coffee
    ex = grocery(("Bananen", 2.0, C.FRUIT_VEGETABLES), ("Kekse", 1.5, C.SNACKS_SWEETS))
    d = decide("r", ex, book, CTX)
    assert d.policy_id == "team-offsite-groceries"
    assert d.outcome is O.AUTO_VALIDATED
    assert len(d.evaluations) == len(book.policies)


def without_default(book: PolicyBook) -> PolicyBook:
    return book.model_copy(update={"policies": [p for p in book.policies if not p.default]})


def test_auto_match_no_policy_for_type(book: PolicyBook) -> None:
    ex = grocery(("Taxi", 20.0, C.TRANSPORT), rtype=ReceiptType.TRANSPORT, day=date(2026, 12, 1))
    d = decide("r", ex, without_default(book), CTX)
    assert d.outcome is O.AUTO_REJECTED
    assert "OUTSIDE_TIME_RANGE" in codes(d) or "NO_MATCHING_POLICY" in codes(d)


# ------------------------------------------------------------------ default policy (fallback)


def test_book_has_one_default(book: PolicyBook) -> None:
    assert book.default_policy is not None
    assert book.default_policy.id == "general-expenses"
    assert not book.default_policy.check_dates


def test_default_accepts_what_no_specific_policy_accepts(book: PolicyBook) -> None:
    # a restaurant receipt from 2014: every dated policy rejects it, the default ignores dates
    ex = grocery(("Cheeseburger", 1.19, C.MEAL), rtype=ReceiptType.RESTAURANT, day=date(2014, 10, 15))
    d = decide("r", ex, book, CTX)
    assert d.policy_id == "general-expenses"
    assert d.outcome is O.AUTO_VALIDATED
    assert d.eligible_amount == 1.19
    assert codes(d) == {"DEFAULT_POLICY"}


def test_specific_policy_wins_over_default(book: PolicyBook) -> None:
    ex = grocery(("Bananen", 2.0, C.FRUIT_VEGETABLES), ("Kekse", 1.5, C.SNACKS_SWEETS))
    assert decide("r", ex, book, CTX).policy_id == "team-offsite-groceries"


def test_specific_review_wins_over_default(book: PolicyBook) -> None:
    # a hotel over the nightly cap: the hotel policy wants a review; the default must not wave it through
    d = decide("r", hotel(400, (date(2026, 12, 1), date(2026, 12, 2))), book, CTX)
    assert d.policy_id == "business-trip-hotel"
    assert d.outcome is O.MANUAL_VALIDATION_NEEDED


def test_default_still_checks_items(book: PolicyBook) -> None:
    ex = grocery(("Bier", 7.49, C.ALCOHOL), rtype=ReceiptType.RESTAURANT, day=date(2014, 10, 15))
    d = decide("r", ex, book, CTX)
    assert d.outcome is O.AUTO_REJECTED
    assert "DEFAULT_POLICY" not in codes(d)


def test_explicit_policy_ignores_the_default(book: PolicyBook) -> None:
    ex = grocery(("Bananen", 2.0, C.FRUIT_VEGETABLES), day=date(2025, 1, 1))
    d = decide("r", ex, book, CTX, "team-offsite-groceries")
    assert d.policy_id == "team-offsite-groceries"
    assert d.outcome is O.AUTO_REJECTED


def test_only_one_default_allowed(book: PolicyBook) -> None:
    data = book.model_dump()
    data["policies"][0]["default"] = True
    with pytest.raises(ValueError, match="only one policy can be the default"):
        PolicyBook.model_validate(data)
