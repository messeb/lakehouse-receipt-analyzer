# Integrating into an existing workflow

The Receipt Analyzer does one thing: it turns a receipt into a decision. Everything around that is left
to your systems: who submits, who pays, who gets notified, where the numbers end up. It has a stable
contract at every edge, so you can plug it into an expense tool, an ERP, a ticketing system or a
Databricks workflow without changing its code.

```mermaid
flowchart LR
  subgraph Yours[Your systems]
    P[Expense portal / ERP]
    M[Mail / SFTP drop]
    W[Payout service]
    N[Slack / Teams / ticketing]
    BI[BI / controlling]
    J[Existing Databricks job]
  end
  P -->|POST /receipts| RA((Receipt Analyzer))
  M -->|files into volume inbox/| RA
  RA -->|webhook on auto_validated / manual_validated| W
  RA -->|webhook on manual_validation_needed / *_rejected| N
  RA -->|jobs.run_now with decision parameters| J
  RA -->|gold_* tables, Unity Catalog grants| BI
```

## Getting receipts in

| Channel | Use when | How |
|---|---|---|
| **REST API** | an existing portal or backend submits | `POST /receipts` (multipart: `file`, `policy_id`, `submitted_by`, `mode=sync\|async`). `sync` answers `200` with the decision; `async` answers `202` with a `Location` header to poll |
| **Volume inbox** | batch: email-to-volume, SFTP, a scanner | copy files into `/Volumes/<catalog>/<schema>/landing/inbox/`; the file-arrival job registers and processes them |
| **Streamlit / Databricks App** | people upload by hand | the app ships with the product; on Databricks, users are identified by SSO (`X-Forwarded-Email`) |
| **Python** | a notebook or job of yours | `build_service().submit(bytes, name, policy_id=..., submitted_by=...)` |

`policy_id` says which purpose the receipt should be valid for. Leave it empty to let the product pick
the best matching policy. Policies are configuration (`config/policies.yaml`), so finance can add a new
event or budget without a code change. See [policies.md](policies.md).

## Getting decisions out

### 1. Push: status webhooks (recommended)

The action dispatcher calls your endpoints when a receipt reaches a status. It is configured in
[`config/actions.yaml`](../config/actions.yaml):

```yaml
actions:
  - name: payout
    on_status: [auto_validated, manual_validated]
    kind: http
    url: ${PAYOUT_URL}
    headers:
      Authorization: Bearer ${PAYOUT_TOKEN}
```

Each call is a `POST` with this JSON body:

```json
{
  "event_id": "3f6c…",
  "receipt_id": "0cec6e9a-8607-469d-8a52-20ce94e18d00",
  "status": "auto_validated",
  "status_version": 2,
  "status_changed_at": "2026-12-08T23:16:15.120000+00:00",
  "submitted_by": "jana",
  "file_name": "grocery-offsite-with-beer.png",
  "policy_id": "team-offsite-groceries",
  "claimed_amount": 16.42,
  "eligible_amount": 8.45,
  "currency": "EUR",
  "decision_source": "rules",
  "reasons": []
}
```

The guarantees your receiver can rely on:

* **At-least-once, deduplicable.** Every call carries `Idempotency-Key: <event_id>:<action>`. Store it
  and ignore repeats; a call that timed out on our side is retried.
* **Only current states.** If a reviewer changes the status before the dispatcher runs, the outdated
  event is skipped. You never get a payout for a receipt that is no longer payable.
* **Retries with backoff.** A `408`, `409`, `425`, `429` or `5xx` answer, or a network error, is
  retried after 1, 2, 4 … minutes (capped at 1 h). Any other `4xx` stops the action (`dead`) and is
  reported by a data quality check.
* **Amounts.** `eligible_amount` is what to pay. It already excludes blocked items such as alcohol or
  the minibar, and includes a reviewer's correction for `manual_validated`.

### 2. Trigger: Databricks jobs

To start an existing Databricks workflow, for example the SAP posting job, use `kind: databricks_job`.
It calls `jobs.run_now` with the payload fields as job parameters and the idempotency key as
`idempotency_token`:

```yaml
  - name: post-to-erp
    on_status: [auto_validated, manual_validated]
    kind: databricks_job
    job_id: ${ERP_POSTING_JOB_ID}
```

### 3. Pull: output tables

The gold tables are the stable, contract-backed interface for analytics and batch consumers. On
Databricks, grant `SELECT` on `<catalog>.<schema>.gold_*`. Locally, read the DuckDB file or export
Parquet with `receipt-analyzer pipeline --parquet-dir`.

| Table | Contract | Typical consumer |
|---|---|---|
| `gold_receipts` | [receipt-decisions](../product/contracts/receipt-decisions.odcs.yaml) | payout batch, audit |
| `gold_review_queue` | receipt-decisions | finance team, ticketing sync |
| `gold_daily_kpis`, `gold_policy_kpis` | [receipt-kpis](../product/contracts/receipt-kpis.odcs.yaml) | controlling dashboards |
| `gold_finding_counts`, `gold_category_spend` | receipt-kpis | policy owners |
| `ops_receipt_status_events` | [receipt-status-events](../product/contracts/receipt-status-events.odcs.yaml) | CDC / event streaming |

```sql
SELECT receipt_id, submitted_by, payable_amount, currency
FROM workspace.receipts.gold_receipts
WHERE is_payable;
```

### 4. Poll: REST

`GET /receipts/{id}` returns the status, extraction, decision with findings, the event history and the
action runs. This suits a portal that shows the user their receipt.

## Bringing your own model

The extractor is configuration:

* `RA_EXTRACTOR=openai`: OpenAI, Azure OpenAI, or any OpenAI-compatible server (Ollama, vLLM, LiteLLM)
  via `RA_OPENAI_BASE_URL`.
* `RA_EXTRACTOR=databricks`: any vision-capable Model Serving endpoint, including external models
  governed by AI Gateway.
* A custom extractor, such as Azure Document Intelligence or Textract, implements one method,
  `extract(document) -> ExtractionRun`, of the `Extractor` protocol in
  `src/receipt_analyzer/extraction/base.py`.

Before switching, run `receipt-analyzer benchmark` against the labelled samples.

## Human in the loop

Every receipt the rules are not sure about goes to `manual_validation_needed`. The reasons include low
confidence, an amount over the auto-approval limit, unknown items, missing hotel dates and model errors.
Reviewers work through the queue in the app, the API (`POST /receipts/{id}/review`) or the CLI. To keep
reviewers in your ticketing tool instead, point the `notify-reviewers` action at it and call the review
endpoint from there.
