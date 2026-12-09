# Policies: what a receipt is valid for

A **policy** is a purpose a receipt can be reimbursed for. Policies live in
[`config/policies.yaml`](../config/policies.yaml). The file is versioned, and the version is stored with
every decision. Every policy is evaluated for every receipt. The decision uses the policy the submitter
chose, or the best match when they chose none. If no policy accepts the receipt, the **default policy**
decides (see below).

## How a receipt is decided

```mermaid
flowchart LR
  F[photo / scan / PDF] --> X["Vision LLM<br/>strict JSON schema"]
  X --> E["Lexicon enrichment<br/>alcohol, tobacco, deposit, minibar"]
  E --> R["Policy rules"]
  R --> D{decision}
  D -->|all checks pass, under the limit| AV[auto_validated]
  D -->|needs a human| MV[manual_validation_needed]
  D -->|clearly invalid| AR[auto_rejected]
```

1. **Extract (LLM).** The model returns structured facts: receipt type, merchant, purchase date, stay
   dates, currency, total, line items with categories, and a confidence.
2. **Enrich (deterministic).** A keyword lexicon fills missing categories and enforces the hard ones.
   "Pils 0,5l" is `ALCOHOL` even if the model says otherwise.
3. **Decide (deterministic, versioned).** The rules check the receipt against the policy:

   | Check | Finding codes |
   |---|---|
   | receipt type | `NOT_A_RECEIPT`, `TYPE_UNCLEAR`, `TYPE_NOT_COVERED`, `NO_MATCHING_POLICY` |
   | dates and time range (hotels: every night) | `DATE_MISSING`, `DATE_IN_FUTURE`, `SUBMITTED_TOO_LATE`, `OUTSIDE_TIME_RANGE`, `PARTIALLY_OUTSIDE_TIME_RANGE` |
   | items: allowed or blocked categories, keyword allowlist | `ITEMS_EXCLUDED`, `BLOCKED_ITEMS`, `NO_ELIGIBLE_ITEMS`, `NO_ITEMS`, `UNCLASSIFIED_ITEMS` |
   | hotel: stay dates, nights, nightly cap | `STAY_DATES_MISSING`, `STAY_DATES_INVALID`, `ZERO_NIGHTS`, `TOO_MANY_NIGHTS`, `OVER_NIGHTLY_CAP` |
   | amounts: currency, total vs. items, approval limit | `CURRENCY_MISMATCH`, `TOTAL_MISSING`, `TOTAL_MISMATCH`, `ABOVE_AUTO_APPROVAL_LIMIT` |
   | model confidence | `LOW_CONFIDENCE` |
   | duplicates | `DUPLICATE_FILE`, `POSSIBLE_DUPLICATE` |
   | fallback | `DEFAULT_POLICY` (info: decided by the default policy) |

   Each finding has a severity:
   - `info`: paid automatically; for example, the beer is dropped and the rest is paid.
   - `review`: goes to a human.
   - `reject`: rejected automatically.

## The three kinds of purpose

```yaml
version: "2026.12.1"

defaults:
  currency: EUR
  min_confidence: 0.80          # below → manual_validation_needed
  auto_approve_max_amount: 150  # above → manual_validation_needed
  max_age_days: 90              # older → auto_rejected

policies:
  # time range + specific groceries
  - id: team-offsite-groceries
    receipt_types: [GROCERY]
    valid_from: 2026-12-01
    valid_to: 2026-12-31
    allowed_categories: [FRUIT_VEGETABLES, BAKERY, DAIRY, PANTRY, SNACKS_SWEETS, COFFEE_TEA, BEVERAGE_NON_ALCOHOLIC]
    blocked_categories: [ALCOHOL, TOBACCO]
    allow_partial_payout: true          # pay the eligible part, drop the beer
    auto_approve_max_amount: 100

  # product allowlist
  - id: office-fruit-and-coffee
    receipt_types: [GROCERY]
    allowed_keywords: [apfel, banane, kaffee, tee, milch]
    allow_partial_payout: false         # anything else → a human decides

  # hotels
  - id: business-trip-hotel
    receipt_types: [HOTEL]
    allowed_categories: [ACCOMMODATION, BREAKFAST, CITY_TAX, PARKING]
    blocked_categories: [MINIBAR, ALCOHOL, TOBACCO]
    require_stay_dates: true
    max_amount_per_night: 180
    max_nights: 14
```

## The default policy

One policy can be marked `default: true`. Auto-detect uses it only as a **fallback**: when none of the
other policies accepts the receipt (all of them reject it, or none covers its type). A specific policy
always wins when it validates the receipt or sends it to review, so hotel caps and event windows still
apply. A policy the submitter picks explicitly is used as is.

```yaml
  - id: general-expenses
    name: General expenses (default)
    default: true
    check_dates: false                  # no time range, receipt age or future-date checks
    receipt_types: [GROCERY, RESTAURANT, HOTEL, TRANSPORT, OTHER]
    blocked_categories: [ALCOHOL, TOBACCO, MINIBAR]
    ignore_categories: [TIP, DEPOSIT, DISCOUNT]
```

It checks only the items: blocked categories are not paid, and a receipt with nothing payable is
rejected. The amount limit (`auto_approve_max_amount`), the confidence check and the duplicate checks
still apply. Decisions made by it carry the finding `DEFAULT_POLICY`, so reviewers and
`gold_finding_counts` can see how often the fallback pays. Remove `default: true` to switch the fallback
off.

The full schema is `Policy` in [`policies.py`](../src/receipt_analyzer/policies.py), and the item
categories are `ItemCategory` in [`models.py`](../src/receipt_analyzer/models.py).

## Changing policies safely

1. Edit `config/policies.yaml` and bump `version`.
2. Run `make test`. The rules have unit tests per check, and the sample receipts must keep their expected
   statuses (`make demo` shows them).
3. Deploy. New decisions record the new version. To re-decide a receipt under the new rules, use
   **Re-run model** in the review queue, or `receipt-analyzer reprocess <id>`.

`gold_finding_counts` shows which findings send most receipts to humans. That is where tuning a limit or
an allowlist pays off.
