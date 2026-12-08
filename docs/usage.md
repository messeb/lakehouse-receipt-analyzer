# Using the product: app, API, CLI, tables

## Streamlit (local) / Databricks App

```bash
make app
```

The app has four tabs:

* **Submit.** Upload a receipt, choose the purpose (or *auto-match*), then choose the mode:
  - **Direct**: wait 3–15 s for the classification.
  - **Async**: get `in_progress` right away; the page polls until a worker or job has decided.
* **Receipts.** Your receipts, their status, extracted fields, items and findings. You can **appeal** a
  rejection.
* **Review queue.** For finance: the receipt image next to the extraction and findings. Approve (optionally
  with a corrected amount), reject, or **re-run** the model.
* **Operations.** Status counts, KPIs, data quality, action runs, and buttons for the worker, the dispatcher
  and the medallion rebuild.

| Submit (direct response) | Receipts |
|---|---|
| ![Submit](images/app-submit.png) | ![Receipts](images/app-receipts.png) |
| **Review queue** | **Operations** |
| ![Review queue](images/app-review.png) | ![Operations](images/app-operations.png) |

## REST API

```bash
make api   # http://localhost:8000/docs
```

Direct (sync) mode returns `200` with the decision:

```bash
curl -F file=@samples/receipts/grocery-offsite-ok.png -F policy_id=team-offsite-groceries \
     -F submitted_by=jana -F mode=sync http://localhost:8000/receipts
```

Async mode returns `202` and a `Location` header to poll:

```bash
curl -i -F file=@samples/receipts/hotel-business-trip-ok.png -F mode=async http://localhost:8000/receipts
```

```bash
curl http://localhost:8000/receipts/<receipt_id>
```

Manual validation:

```bash
curl -X POST http://localhost:8000/receipts/<receipt_id>/review \
     -H 'content-type: application/json' \
     -d '{"reviewer": "beth", "approve": true, "eligible_amount": 42.1, "comment": "checked"}'
```

| Endpoint | Purpose |
|---|---|
| `POST /receipts` | upload (`mode=sync` → 200 with decision, `mode=async` → 202 + `Location`) |
| `GET /receipts`, `GET /receipts/{id}` | list / status, extraction, decision, findings |
| `POST /receipts/{id}/review` · `/appeal` · `/reprocess` | manual decision, appeal a rejection, re-run the model |
| `GET /products`, `/contracts`, `/contracts/{id}`, `/policies` | **discovery** port |
| `GET /quality`, `/service-levels`, `/user-activities` | **observability** port |
| `POST /pipelines/{worker\|dispatch\|medallion}/run` | **control** port |
| `POST /mock/payout`, `/mock/notify`, `GET /mock/calls` | local stand-ins for the action endpoints |

## CLI

```bash
uv run receipt-analyzer --help
```

```bash
uv run receipt-analyzer submit receipt.jpg --policy business-trip-hotel --user jana [--async]
```

```bash
uv run receipt-analyzer status <receipt_id>
```

```bash
uv run receipt-analyzer list --status manual_validation_needed
```

```bash
uv run receipt-analyzer review <receipt_id> --approve --reviewer beth --amount 120
```

```bash
uv run receipt-analyzer worker --loop            # async processing
```

```bash
uv run receipt-analyzer dispatch --loop          # status → endpoint calls (cron)
```

```bash
uv run receipt-analyzer pipeline                 # rebuild silver + gold (+ Parquet export)
```

```bash
uv run receipt-analyzer quality                  # Data QoS checks (exit 1 on error)
```

## Consuming the output ports

Locally, query the DuckDB file (`data/receipts.duckdb`) or a Parquet export (`receipt-analyzer pipeline --parquet-dir data/parquet`). On Databricks, query
`<catalog>.<schema>.gold_*` with Unity Catalog grants.

```sql
-- payout system: everything payable
SELECT receipt_id, submitted_by, payable_amount, currency, policy_id
FROM gold_receipts WHERE is_payable;

-- controlling: automation rate and decision latency per day
SELECT upload_date, receipts, automation_rate, payable_amount, p95_seconds_to_decision FROM gold_daily_kpis;

-- policy owners: why receipts are not automated
SELECT policy_id, code, receipts FROM gold_finding_counts ORDER BY receipts DESC;
```

To react to status changes instead of polling, add an action to `config/actions.yaml`.
