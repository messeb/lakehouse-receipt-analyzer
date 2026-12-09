# Deploying to Databricks

Everything Databricks-specific is in `databricks.yml` (Databricks Asset Bundle), `databricks/notebooks/` and
`app/`. The bundle has never been deployed from this repository's CI: no workspace is connected. Run
`make bundle-validate` against your workspace first.

## What gets deployed

| Resource | Name | Purpose |
|---|---|---|
| schema | `${catalog}.${schema}` (default `workspace.receipts`; in `dev` mode `workspace.dev_<user>_receipts`) | bronze, ops, silver and gold tables |
| volume | `${catalog}.${schema}.landing` | uploaded receipts; `inbox/` for files dropped in directly |
| job | `receipt_processing` | **file-arrival trigger** on the volume: setup → process (LLM + rules) → silver → gold → data quality |
| job | `receipt_actions` | **every 5 minutes**: call the payout and notification endpoints per status change |
| job | `receipt_ai_functions_batch` | optional: SQL-only extraction with `ai_parse_document` + `ai_query`, compared with production |
| app | `receipt-analyzer` | the Streamlit UI (upload, sync/async, review queue, operations) |

In the `dev` target, resources get a `[dev <user>]` prefix and triggers and schedules are paused (development
mode). In `prod`, they run.

## Prerequisites

* Unity Catalog enabled, plus a catalog you can create schemas in. `make bundle-deploy` detects it
  (`workspace`, else `main`, else the first other catalog, see
  [`databricks/detect.py`](../databricks/detect.py)); set `CATALOG=<name>` or
  `--var catalog=<name>` to choose. Databricks Free Edition works with the defaults.
* A **vision-capable** Model Serving endpoint. This means a Foundation Model API pay-per-token model that
  accepts images, or an external model endpoint (OpenAI, Anthropic, Azure OpenAI). `make bundle-deploy`
  picks the best one your workspace offers (`databricks serving-endpoints list`): Claude Sonnet, then
  GPT-5, Gemini, Claude Haiku or Opus, Llama 4 Maverick, Gemma 3. Set it with `SERVING_ENDPOINT=<name>`
  or `--var serving_endpoint=<name>`. The model must accept image input and structured outputs.
* A SQL warehouse for the app (the default lookup is `Serverless Starter Warehouse`; override `warehouse_id`).
* Databricks CLI ≥ 0.250 and authentication: `databricks auth login --host https://<workspace>`.

## Python runtime

The project targets **Python 3.14** (`requires-python = ">=3.14"`). The Databricks runtimes are older:

* serverless jobs run Python 3.12,
* Databricks Apps default to Python 3.11.

CI compiles the shared code with Python 3.11 and 3.12 to keep it runnable there. The notebooks install the
package with `pip install --ignore-requires-python ../..`. Once your workspace offers a Python 3.14 runtime
(or an App pinned to 3.14 through uv), drop the flag. Check the current runtime versions in the Databricks
release notes for serverless environments and Apps.

## Deploy

```bash
make bundle-validate TARGET=dev
```

```bash
make bundle-deploy TARGET=dev
```

```bash
make run-processing TARGET=dev   # creates the tables once (task 00_setup)
```

```bash
make run-app TARGET=dev          # start the app
```

To remove everything again:

```bash
make take-down TARGET=dev
```

`databricks bundle destroy` alone cannot do this: the bundle owns the schema, but not the tables the jobs
create in it, and Unity Catalog refuses to drop a schema that is not empty. `make take-down` reads the
deployed schema name from `databricks bundle summary` (in `dev` mode `dev_<user>_receipts`), drops it
with `databricks schemas delete --force`, then runs `databricks bundle destroy` for the app, the jobs and
the files. It asks for confirmation; `AUTO_APPROVE=1` skips that.

`make bundle-deploy` first runs `make app-vendor`. This copies `src/receipt_analyzer` and `config/` into
`app/` (both gitignored), because a Databricks App only ships its own folder. The notebooks install the
package from the bundle root with `pip install ../..` and then restart Python. They call pip from Python
instead of the `%pip` magic, which prints a "you may need to restart the kernel" note on every run; pip's
output only shows up if the install fails.

## Permissions

The app runs as its own **service principal**. The bundle grants it the warehouse (`CAN_USE`), the serving
endpoint (`CAN_QUERY`) and the volume (`WRITE_VOLUME`). The schema is not an app resource type, so the
setup task of `receipt_processing` grants the rest. It runs as the schema owner, looks up the app's
service principal by name (job parameter `app_name`, bundle variable `app_name`) and runs, idempotently:

```sql
GRANT USE CATALOG ON CATALOG workspace TO `<app-service-principal-application-id>`;
GRANT USE SCHEMA, SELECT, MODIFY, CREATE TABLE ON SCHEMA workspace.receipts TO `<app-service-principal-application-id>`;
GRANT READ VOLUME, WRITE VOLUME ON VOLUME workspace.receipts.landing TO `<app-service-principal-application-id>`;
```

In `dev` mode the schema is `dev_<user>_receipts`. `USE CATALOG` needs ownership or `MANAGE` on the
catalog; the task skips it with a note when it cannot grant it (on Free Edition all users already have
it). Without these grants the app stops at start-up with `PERMISSION_DENIED ... CREATE TABLE`: run
`make run-processing`, then restart the app.

App users who review receipts are identified by the `X-Forwarded-Email` header that Databricks Apps sets.
Restrict who can open the app with the app's permissions (`CAN_USE`).

## Secrets for the action endpoints

The `receipt_actions` job exports every key of the secret scope (`--var secret_scope`, default
`receipt-analyzer`) as an environment variable. `${PAYOUT_TOKEN}` in `config/actions.yaml` then resolves to the
secret of that name:

```bash
databricks secrets create-scope receipt-analyzer
```

```bash
databricks secrets put-secret receipt-analyzer PAYOUT_URL --string-value https://payments.example.com/api/payouts
```

```bash
databricks secrets put-secret receipt-analyzer PAYOUT_TOKEN
```

Without the scope, the defaults in `actions.yaml` apply, which are the local mock endpoints. Disable or
change the actions before you deploy to `prod`. To start a Databricks job instead of calling HTTP (for
example an existing payout workflow), enable `start-payout-job` and set `PAYOUT_JOB_ID`.

## Async processing on Databricks

* Uploads through the app land in the volume. The **file-arrival trigger** starts `receipt_processing` within
  about a minute; it is queued and never runs twice in parallel.
* Files copied straight into `/Volumes/<catalog>/<schema>/landing/inbox/`, by an SFTP drop or an
  email-to-volume integration, are registered as uploads by the same job. This is the batch input channel.
* For lower latency, set `RA_ASYNC_TRIGGER=job` and `RA_PROCESSING_JOB_ID=<job id>` in the app environment.
  The app then calls `jobs.run_now(receipt_id=...)` right after the upload.
* Direct (sync) mode calls the serving endpoint from the app itself; no job is involved.

## Cost notes

* The processing job runs only on file arrival and is short. Use serverless jobs compute, or a small
  single-node job cluster.
* `receipt_actions` runs every 5 minutes, about 288 runs a day. If payouts are not time-critical, change the
  cron to hourly, or run the dispatcher as a step at the end of `receipt_processing`.
* LLM cost is about one request per receipt (plus re-runs). Watch `input_tokens` and `output_tokens` in
  `bronze_receipt_extractions`.
