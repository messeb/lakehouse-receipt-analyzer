# Operations

## Statuses

| Status | Meaning | Set by | Next |
|---|---|---|---|
| `in_progress` | uploaded, model running or queued | upload, re-run | the three below |
| `auto_validated` | rules passed; payout can run automatically | rules | terminal (payable) |
| `manual_validation_needed` | a human must check (low confidence, over limit, unknown items, missing data, model error, stuck) | rules, worker, appeal | `manual_validated`, `manual_rejected`, `in_progress` |
| `manual_validated` | a human approved; payout can run (optionally with a corrected amount) | reviewer | terminal (payable) |
| `auto_rejected` | rules rejected it (outside the time range, wrong type, duplicate, too old, nothing eligible) | rules | `manual_validation_needed` (appeal) |
| `manual_rejected` | a human rejected the payout | reviewer | terminal |

Review from the Streamlit **Review queue** tab, the API, or the CLI:

```bash
uv run receipt-analyzer list --status manual_validation_needed
```

```bash
uv run receipt-analyzer review <receipt-id> --approve --reviewer beth --amount 42.10 --comment "checked"
```

```bash
uv run receipt-analyzer appeal <receipt-id> --user jana
```

## The action dispatcher (cron)

`config/actions.yaml` maps statuses to actions. One run of the dispatcher:

1. Reads the **current** status events: an event whose receipt has since moved on is skipped, so a
   reviewer's correction never triggers a stale payout.
2. Skips any `(event, action)` pair that is already `succeeded`, `dead`, or waiting for its next attempt
   (`ops_action_runs`).
3. Calls the action. HTTP calls carry a JSON body (`event_id`, `receipt_id`, `status`, `amount`, `currency`,
   `policy_id`, ...) and an `Idempotency-Key: <event_id>:<action>` header.
4. Records the outcome:
   - 2xx means `succeeded`.
   - A 408, 409, 425, 429 or 5xx answer, a timeout or a network error means `failed`, retried after 1, 2, 4 … minutes.
   - Any other 4xx, or running out of `max_attempts`, means `dead`.

Ways to run it:

* Local, as a loop:

  ```bash
  uv run receipt-analyzer dispatch --loop --interval 60
  ```

* With cron:

  ```cron
  */5 * * * * cd /srv/receipt-analyzer && uv run receipt-analyzer dispatch
  ```

* On Databricks: the `receipt_actions` job, every 5 minutes.
* From the control port: `POST /pipelines/dispatch/run`.

Preview without calling anything:

```bash
uv run receipt-analyzer dispatch --dry-run
```

Receivers must be idempotent on `Idempotency-Key`. A call that succeeded on the receiver's side while its
response timed out is retried.

## Worker

Async uploads stay `in_progress` until a worker processes them:

```bash
uv run receipt-analyzer worker --loop      # local
```

The worker leases a receipt for `RA_LEASE_SECONDS` (default 300). A receipt whose lease expired is picked up
again; after 5 attempts it goes to `manual_validation_needed` with the comment `PROCESSING_FAILED`.

## Monitoring

* `receipt-analyzer quality` (and the job task `data_quality`) writes `ops_data_quality_results`. It exits
  non-zero, and the job fails, on an `error`-severity check.
* `GET /quality`, `GET /service-levels` and `GET /user-activities` are the observability port.
* `gold_daily_kpis` holds volume, automation rate, payout and decision latency (p50/p95).
* `gold_finding_counts` shows why receipts are not automated. It is the input for tuning policies.

## Changing policies, rules, prompt or model

| Change | Do |
|---|---|
| `config/policies.yaml` | bump `version`; new decisions record it; re-run a receipt with **Re-run model** to re-decide |
| `rules.py` | bump `RULES_VERSION`; add a test in `tests/test_rules.py` |
| prompt (`extraction/prompt.md`) | bump `PROMPT_VERSION`; run `receipt-analyzer benchmark` with the real model |
| model (`RA_MODEL` / `RA_SERVING_ENDPOINT`) | run the benchmark first; compare in `receipt_ai_functions_batch` |
| output table columns | bump the contract version in `product/contracts/` (a breaking change is a major bump) |

## Data protection

Receipts can contain personal data: names, card digits, addresses and hotel guests. `data/` is gitignored.
On Databricks, the volume and tables are governed by Unity Catalog grants. `submitted_by` is classified
`confidential` in the contracts. Retention is set in the contracts and must be enforced by a scheduled
`DELETE` or `VACUUM` in your environment; this repository does not do that for you.
