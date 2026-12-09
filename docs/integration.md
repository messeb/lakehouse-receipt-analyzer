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

Every action gets the same body. The status tells your receiver which case it is in. The full
reference is in [What your endpoint receives](#what-your-endpoint-receives) below. In short:

* **Payout** (`auto_validated`, `manual_validated`): pay `eligible_amount` to `submitted_by`.
* **Reviewers** (`manual_validation_needed`): `reasons` says what to check.
* **Submitter** (`auto_rejected`, `manual_rejected`): `reasons` says why nothing is paid.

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

#### What your endpoint receives

**Request.** One `POST` per receipt, action and status change, to the action's `url`:

```http
POST /payout HTTP/1.1
Content-Type: application/json
Idempotency-Key: 534634f4-4af8-44cd-8e08-f9f58becca0f:payout
Authorization: Bearer <PAYOUT_TOKEN>
```

| Header | Value |
|---|---|
| `Content-Type` | `application/json`, unless the action sets its own |
| `Idempotency-Key` | `<event_id>:<action name>`. The same on every retry of this call, different for each action. |
| anything under `headers:` | as configured, with `${VAR}` replaced from the environment. A missing variable stops the action (`dead`) instead of sending an empty token. |

**Body fields.**

| Field | Type | Meaning |
|---|---|---|
| `event_id` | string (UUID) | The status change that triggered the call. Unique per change. |
| `receipt_id` | string (UUID) | The receipt. Use it with `GET /receipts/{id}` for the extraction, the findings and the history. |
| `status` | string | The new status: `auto_validated`, `manual_validated`, `manual_validation_needed`, `auto_rejected` or `manual_rejected`. `in_progress` is never sent by the shipped config. |
| `status_version` | integer | Counts the status changes of this receipt: `2` after the first decision, higher after a review or an appeal. If you get two calls for one receipt, the higher version wins. |
| `status_changed_at` | string | When the status changed, ISO 8601 in UTC. |
| `submitted_by` | string or null | Who uploaded the receipt. |
| `file_name` | string or null | The uploaded file's name. |
| `policy_id` | string or null | The purpose the receipt was checked against, e.g. `team-offsite-groceries` or the default `general-expenses`. See [policies.md](policies.md). |
| `claimed_amount` | number or null | The receipt total as extracted. |
| `eligible_amount` | number or null | What to pay. `0.0` for rejections. For `manual_validated` it is the reviewer's amount. |
| `currency` | string or null | ISO 4217 code, e.g. `EUR`. |
| `decision_source` | string or null | `rules` for an automatic decision, `manual` after a review. |
| `reasons` | list of strings | The warnings and errors of the decision, written for people. Empty when all checks passed and after a review. |

The amounts and `currency` are `null` only when there is no decision yet. That happens when processing
failed several times and the receipt went to a reviewer without one. Amounts are numbers, not strings;
round to the currency's minor unit before you book them.

Example bodies, captured from the sample receipts:

<details open>
<summary><b>payout</b>: <code>auto_validated</code></summary>

```json
{
  "event_id": "534634f4-4af8-44cd-8e08-f9f58becca0f",
  "receipt_id": "4c2af82c-1880-417a-8419-82dc5dbc933d",
  "status": "auto_validated",
  "status_version": 2,
  "status_changed_at": "2026-12-09T20:49:03.094638+00:00",
  "submitted_by": "jana",
  "file_name": "grocery-offsite-ok.png",
  "policy_id": "team-offsite-groceries",
  "claimed_amount": 19.6,
  "eligible_amount": 19.6,
  "currency": "EUR",
  "decision_source": "rules",
  "reasons": []
}
```

</details>

<details>
<summary><b>notify-reviewers</b>: <code>manual_validation_needed</code></summary>

```json
{
  "event_id": "6be7fd06-7d78-4b84-a44c-2c3a7e2af62b",
  "receipt_id": "a55eea0d-d7f3-4b88-ac09-193d94ce713f",
  "status": "manual_validation_needed",
  "status_version": 2,
  "status_changed_at": "2026-12-09T20:49:03.712828+00:00",
  "submitted_by": "jana",
  "file_name": "grocery-office-fruit-coffee.png",
  "policy_id": "office-fruit-and-coffee",
  "claimed_amount": 33.16,
  "eligible_amount": 28.58,
  "currency": "EUR",
  "decision_source": "rules",
  "reasons": [
    "1 item(s) not reimbursed (Zartbitter Schokolade); payout reduced to 28.58."
  ]
}
```

</details>

<details>
<summary><b>notify-submitter</b>: <code>auto_rejected</code></summary>

```json
{
  "event_id": "eaa8d30b-298f-4295-b965-81d02bd288db",
  "receipt_id": "0081c1fd-657a-42b6-85f6-6cc9bc848bb4",
  "status": "auto_rejected",
  "status_version": 2,
  "status_changed_at": "2026-12-09T20:49:03.516273+00:00",
  "submitted_by": "jana",
  "file_name": "grocery-outside-range.png",
  "policy_id": "team-offsite-groceries",
  "claimed_amount": 7.06,
  "eligible_amount": 0.0,
  "currency": "EUR",
  "decision_source": "rules",
  "reasons": [
    "Purchase date 2026-11-20 is outside 2026-12-01 to 2026-12-31."
  ]
}
```

</details>

<details>
<summary><b>payout</b> after a review: <code>manual_validated</code></summary>

The reviewer approved the receipt and set the amount. `decision_source` is `manual` and `reasons` is
empty.

```json
{
  "event_id": "87769d71-21c7-4693-83e0-2c1294a76462",
  "receipt_id": "ea2a5204-f205-490a-8edb-772734eb49aa",
  "status": "manual_validated",
  "status_version": 3,
  "status_changed_at": "2026-12-09T20:49:05.656536+00:00",
  "submitted_by": "jana",
  "file_name": "grocery-blurry-low-confidence.png",
  "policy_id": "team-offsite-groceries",
  "claimed_amount": 7.67,
  "eligible_amount": 7.67,
  "currency": "EUR",
  "decision_source": "manual",
  "reasons": []
}
```

</details>

<details>
<summary><b>notify-submitter</b> after a review: <code>manual_rejected</code></summary>

```json
{
  "event_id": "2bb8d284-a5e2-4951-9d52-bff4e807c95f",
  "receipt_id": "036fa96e-a9bf-4222-97a4-970734c640c8",
  "status": "manual_rejected",
  "status_version": 3,
  "status_changed_at": "2026-12-09T20:49:05.752609+00:00",
  "submitted_by": "jana",
  "file_name": "hotel-missing-dates.png",
  "policy_id": "business-trip-hotel",
  "claimed_amount": 137.0,
  "eligible_amount": 0.0,
  "currency": "EUR",
  "decision_source": "manual",
  "reasons": []
}
```

</details>

After a review `reasons` is empty. The reviewer's comment is not in the body: it is in the status
history, under `events[].comment` in `GET /receipts/{id}`.

**Response.** Any `2xx` means delivered; the body is ignored, and its first 500 characters are kept in
`ops_action_runs` for debugging. Answer quickly (the default timeout is 10 s) and do the work
afterwards. If you already processed the `Idempotency-Key`, answer `2xx` again; do not answer `409`,
because `409` is retried.

**Try it locally.** With `receipt-analyzer serve-api` running, the default URLs point at the built-in
mocks. `POST /mock/payout` and `POST /mock/notify` accept any body and answer
`{"accepted": true, "duplicate": false}`, with `"duplicate": true` for a key they have seen.
`GET /mock/calls` lists what they received:

```bash
uv run receipt-analyzer dispatch
curl -s localhost:8000/mock/calls | jq '.[-1]'
```

The `log` action kind writes the same body, plus `action` and `idempotency_key`, as one JSON line per
call to a file. `config/actions.demo.yaml`, which `make demo` uses, writes them to `data/outbox/`. Use it
to check the bodies without an endpoint.

### 2. Trigger: Databricks jobs

To start an existing Databricks workflow, for example the SAP posting job, use `kind: databricks_job`.
It calls `jobs.run_now` with the same fields as job parameters and the idempotency key (first 64
characters) as `idempotency_token`. Job parameters are strings: numbers become text, `null` becomes an empty string,
and `reasons` is a JSON-encoded list. Read them with `dbutils.widgets.get("eligible_amount")`.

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
