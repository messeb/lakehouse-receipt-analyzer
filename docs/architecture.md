# Architecture

The Receipt Analyzer is one Python package (`src/receipt_analyzer`) with two backends:

| | local | Databricks |
|---|---|---|
| SQL engine | DuckDB file (`data/receipts.duckdb`) | SQL warehouse (app, API) · Spark (jobs) |
| SQL dialect | Databricks SQL, transpiled with sqlglot | Databricks SQL as written |
| Files | `data/landing/` | Unity Catalog volume `/Volumes/<catalog>/<schema>/landing` |
| Vision LLM | OpenAI or any OpenAI-compatible API (Ollama, vLLM, Azure) · offline fixture | Model Serving endpoint (Foundation Model API or external model) |
| Async processing | background thread or `receipt-analyzer worker` | file-arrival job `receipt_processing` |
| Actions cron | `receipt-analyzer dispatch --loop` / system cron | scheduled job `receipt_actions` (every 5 min) |
| UI | `streamlit run app/app.py` | Databricks App `receipt-analyzer` |

All SQL (DDL, repository queries, silver, gold, quality checks) is written **once** in Databricks SQL.
`sql_compat.to_duckdb` transpiles it for DuckDB. The tests run the same SQL on DuckDB, and `make test-spark`
runs it on local Spark + Delta.

## Flow

```mermaid
flowchart LR
  subgraph In[Input ports]
    ST[Streamlit / Databricks App]
    API[REST POST /receipts]
    VOL[Volume inbox/]
  end
  ST & API & VOL --> SUB[ReceiptService.submit]
  SUB -->|file| FILES[(files / volume)]
  SUB -->|row| BU[(bronze_receipt_uploads)]
  SUB -->|in_progress| STATE[(ops_receipt_state + status_events)]
  SUB -->|sync: now · async: worker/job| PROC[process]
  PROC --> LLM[Vision LLM<br/>strict JSON schema]
  LLM --> BE[(bronze_receipt_extractions)]
  PROC --> LEX[lexicon enrichment] --> RULES[policy rules<br/>config/policies.yaml]
  RULES --> DEC[(ops_receipt_decisions)]
  RULES -->|status| STATE
  STATE --> DISP[action dispatcher<br/>cron] -->|HTTP / Databricks job| EXT[payout · notifications]
  DISP --> AR[(ops_action_runs)]
  BE & DEC & STATE --> SILVER[silver_*] --> GOLD[gold_*]
  GOLD --> OUT[Output ports: receipts · status-events · kpis]
```

## Medallion layers

| Layer | Tables | Written by | Notes |
|---|---|---|---|
| bronze | `bronze_receipt_uploads`, `bronze_receipt_extractions` | service (append-only) | raw facts: file metadata and the model's raw JSON answer, incl. tokens and latency |
| ops | `ops_receipt_state`, `ops_receipt_status_events`, `ops_receipt_decisions`, `ops_action_runs`, `ops_data_quality_results` | service, dispatcher, quality | the workflow's system of record (transactional, small updates) |
| silver | `silver_receipts`, `silver_receipt_items`, `silver_receipt_decisions`, `silver_decision_findings` | `receipt-analyzer pipeline` / job tasks `silver` | latest extraction per receipt, typed and exploded |
| gold | `gold_receipts`, `gold_daily_kpis`, `gold_policy_kpis`, `gold_finding_counts`, `gold_review_queue`, `gold_category_spend` | `receipt-analyzer pipeline` / job task `gold` | the output ports |

The `ops` tables sit next to bronze rather than inside it: they are mutable state, not raw input.
Silver and gold are rebuilt with `CREATE OR REPLACE TABLE ... AS SELECT`. They are idempotent and cheap at
receipt volumes; switch them to incremental `MERGE` or streaming tables only if the volume calls for it.

## Classification

1. **Extraction (LLM).** The vision model returns a `ReceiptExtraction` that matches a strict JSON schema
   generated from the pydantic model: type, retailer, dates, stay dates, currency, total, line items with
   categories, and a confidence. A failed call or invalid JSON is stored as an error, and the receipt goes to
   manual validation.
2. **Enrichment (deterministic).** A keyword lexicon (`categorize.py`) fills missing categories and overrides
   hard categories (alcohol, tobacco, deposit, minibar), so blocked items do not depend on the model alone.
3. **Rules (deterministic, versioned).** `rules.py` evaluates every policy:
   - time range (hotel: every night of the stay)
   - age of the receipt
   - receipt type
   - allowed and blocked categories or keywords
   - partial payout
   - nightly cap and number of nights
   - currency
   - total vs. sum of the items
   - confidence threshold
   - auto-approval limit
   - duplicate files and possible duplicate receipts

   The result is the outcome (`auto_validated`, `manual_validation_needed` or `auto_rejected`), the eligible
   amount and a list of findings with codes.
4. **Decision → status.** Rules version, prompt version, model and policy version are stored with every decision.

## Status machine

```mermaid
stateDiagram-v2
  [*] --> in_progress: upload
  in_progress --> auto_validated: rules pass
  in_progress --> manual_validation_needed: review needed / extraction failed / stuck
  in_progress --> auto_rejected: rules reject
  manual_validation_needed --> manual_validated: reviewer approves
  manual_validation_needed --> manual_rejected: reviewer rejects
  manual_validation_needed --> in_progress: re-run model
  auto_rejected --> manual_validation_needed: appeal
  auto_validated --> [*]
  manual_validated --> [*]
  manual_rejected --> [*]
```

* Every change is an event in `ops_receipt_status_events` and increments `ops_receipt_state.version`.
* Changes are compare-and-set on `version`, so two reviewers or workers cannot overwrite each other.
* Workers take a **lease** (`lease_owner`, `lease_until`) before processing. A crashed worker's lease
  expires, and the receipt is picked up again. After `max_attempts` it goes to `manual_validation_needed`.
* Payable states are `auto_validated` and `manual_validated`. Terminal states are those two and `manual_rejected`.

## Actions (transactional outbox)

The dispatcher reads **current** status events, meaning those whose version equals the receipt's current
version. It skips any `(event, action)` pair it has already handled in `ops_action_runs`, and calls the
configured action:

- an HTTP endpoint, with an `Idempotency-Key` header
- a Databricks job, via `run_now` with an idempotency token
- a JSONL log

Failures are retried with exponential backoff. A non-retryable 4xx answer, or exhausting the attempts, marks
the run `dead`; a data quality check reports dead runs. Because the dispatcher reads committed rows, it works
the same on DuckDB and Delta, and it needs no message broker.

## Sync vs. async

* **Direct (sync).** `submit` processes in the request. The caller gets the classification and status in the
  response (Streamlit, `POST /receipts`, `receipt-analyzer submit`). This takes about 3–15 s with a real LLM.
* **Async.** `submit` returns `in_progress` (HTTP 202 with a `Location` header). Processing runs in:
  - a background thread (local default),
  - `receipt-analyzer worker`,
  - the Databricks `receipt_processing` job, triggered by file arrival or by `RA_ASYNC_TRIGGER=job` with
    `jobs.run_now`.

  Clients poll `GET /receipts/{id}` or receive the status webhook from the dispatcher.
