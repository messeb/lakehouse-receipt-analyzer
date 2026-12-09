<p align="center">
  <img src="docs/images/social-preview.png" alt="Receipt Analyzer: upload a receipt, get a reimbursement decision in seconds" width="100%">
</p>

<p align="center">
  <a href="https://github.com/messeb/lakehouse-receipt-analyzer/actions/workflows/ci.yml"><img src="https://github.com/messeb/lakehouse-receipt-analyzer/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.14-3776AB?logo=python&logoColor=white" alt="Python 3.14">
  <img src="https://img.shields.io/badge/uv-managed-DE5FE9" alt="uv">
  <img src="https://img.shields.io/badge/Databricks-Bundle%20%C2%B7%20Jobs%20%C2%B7%20App-FF3621?logo=databricks&logoColor=white" alt="Databricks">
  <img src="https://img.shields.io/badge/DuckDB-local-FFF000?logo=duckdb&logoColor=black" alt="DuckDB">
  <img src="https://img.shields.io/badge/data%20product-ODPS%20%C2%B7%20ODCS-0b8a6a" alt="ODPS / ODCS">
  <img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT">
</p>

# Receipt Analyzer

**An end-to-end data product that turns receipt photos into reimbursement decisions.** Employees upload a
receipt. A vision LLM reads it, and versioned business rules decide whether it is valid for a purpose:

- a **time range**,
- **specific groceries**,
- a **hotel stay**.

The rules also decide **how much to pay out**. Clear cases are approved or rejected automatically. Everything
else lands in a review queue for finance. Every status change can call your payout service, Slack or an
existing Databricks job.

It runs on your laptop with DuckDB, offline in five minutes, and deploys to **Databricks** with one
command: Unity Catalog, Model Serving, file-arrival jobs, a scheduled dispatcher and a Databricks App.
Both run the same code and the same SQL.

<table>
  <tr>
    <td width="50%"><img src="docs/images/app-submit.png" alt="Submit a receipt and get a direct decision"><br><sub><b>Direct decision.</b> The beer is dropped, the rest is paid automatically.</sub></td>
    <td width="50%"><img src="docs/images/app-review.png" alt="Review queue"><br><sub><b>Human in the loop.</b> A blurry photo goes to finance with the model's reading.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/app-receipts.png" alt="Receipts with extraction and findings"><br><sub><b>Explainable.</b> Every decision shows its items, findings and history.</sub></td>
    <td width="50%"><img src="docs/images/app-operations.png" alt="Operations dashboard"><br><sub><b>Operable.</b> Automation rate, payout, why receipts need a human, and action runs.</sub></td>
  </tr>
</table>

## What you get

| | |
|---|---|
| 📤 **Three ways in** | Streamlit / Databricks App, REST API (`sync` → 200 with the decision, `async` → 202 + polling), or files dropped into a Unity Catalog volume |
| 👁️ **LLM extraction** | Vision model with a strict JSON schema; works with OpenAI, any OpenAI-compatible server (Ollama, vLLM, Azure) or a Databricks Model Serving endpoint |
| 📐 **Deterministic decisions** | Versioned rules over [`config/policies.yaml`](config/policies.yaml): time ranges, item categories or allowlists, nightly caps, approval limits, duplicates, confidence |
| 🔁 **Six-status workflow** | `in_progress` → `auto_validated` · `manual_validation_needed` · `auto_rejected` → `manual_validated` · `manual_rejected`, with event log, optimistic locking and processing leases |
| 💸 **Status-driven actions** | A cron dispatcher calls your endpoints (or Databricks jobs) per status change, with idempotency keys, retries and backoff |
| 🥇 **Medallion layers** | bronze → ops → silver → gold, written once in Databricks SQL and transpiled to DuckDB |
| 📜 **A real data product** | [ODPS](product/odps.yaml) descriptor, [ODCS contracts](product/contracts/) per port, Data QoS checks, discovery, observability and control endpoints |
| ✅ **Tested both ways** | Unit and integration tests on DuckDB, plus the Databricks code path on local Spark + Delta in CI |

### Why it's built this way

- **The LLM reads, the rules decide.** Money is never decided by a prompt. Every decision stores its rules,
  prompt, model and policy version, plus a list of findings. A classical ML baseline was evaluated and
  rejected; see [ADR 0001](docs/adr/0001-llm-extraction-with-deterministic-rules.md).
- **Automation proposes, humans approve the irreversible.** Low confidence, high amounts, unknown items or
  model errors always go to a person.
- **Production patterns, not demo shortcuts.** The action dispatcher works as a transactional outbox: only
  the *current* status triggers actions, and each action runs at most once per change. Status changes use
  compare-and-set, workers take leases, and stuck receipts fall back to manual review.

```mermaid
flowchart LR
  U["📤 Upload<br/>App · REST · Volume"] --> X["👁️ Vision LLM<br/>strict JSON"]
  X --> R["📐 Policy rules<br/>versioned"]
  R --> S{{"Status"}}
  S -->|auto_validated / manual_validated| P["💸 Payout webhook / job"]
  S -->|manual_validation_needed| H["🧑‍⚖️ Review queue"]
  H --> S
  S -.-> G[("🥇 gold tables<br/>KPIs · contracts")]
```

---

## Run it locally

You need [uv](https://docs.astral.sh/uv/). Python 3.14 is installed by uv if missing. No API key is
needed: the default `fixture` extractor reads the ground truth embedded in the bundled synthetic
receipts, so everything below runs offline and deterministically.

```bash
git clone https://github.com/messeb/lakehouse-receipt-analyzer.git
```

```bash
cd lakehouse-receipt-analyzer && make setup
```

```bash
make demo
```

`make demo` classifies the ten sample receipts, builds silver and gold, fires the actions and runs the
data quality checks:

```
✓ grocery-offsite-ok.png               auto_validated
✓ grocery-offsite-with-beer.png        auto_validated             ITEMS_EXCLUDED
✓ grocery-outside-range.png            auto_rejected              OUTSIDE_TIME_RANGE
✓ grocery-office-fruit-coffee.png      manual_validation_needed   ITEMS_EXCLUDED
✓ hotel-business-trip-ok.png           auto_validated             ITEMS_EXCLUDED
✓ hotel-over-nightly-cap.pdf           manual_validation_needed   OVER_NIGHTLY_CAP
✓ hotel-missing-dates.png              manual_validation_needed   STAY_DATES_MISSING
✓ not-a-receipt-brochure.png           auto_rejected              NOT_A_RECEIPT
✓ grocery-blurry-low-confidence.png    manual_validation_needed   LOW_CONFIDENCE
✓ restaurant-conference-dinner.png     auto_validated             ITEMS_EXCLUDED
...
quality: all checks passed
```

Then open the app or the API:

```bash
make app          # Streamlit on http://localhost:8501
```

```bash
make api          # REST API + management endpoints on http://localhost:8000/docs
```

For async uploads and the cron-style actions, run these next to the app:

```bash
make worker       # processes async uploads
```

```bash
make dispatch     # calls the action endpoints every 60 s
```

### Analyze your own receipts

The default `fixture` extractor makes no LLM call: it can only read the generated samples. Any other
photo or PDF ends up in `manual_validation_needed` with `EXTRACTION_NOT_PARSABLE`. To read real
receipts, switch on a vision model.

**1. Create your `.env`** in the repository root (it is git-ignored):

```bash
cp .env.example .env
```

**2. Pick a vision model** and set it in `.env`. Choose one of the three options:

OpenAI:

```bash
RA_EXTRACTOR=openai
OPENAI_API_KEY=sk-...
RA_MODEL=gpt-4.1-mini
```

Ollama, fully local, after `ollama pull qwen2.5vl`. Ollama ignores the key, but the client needs one:

```bash
RA_EXTRACTOR=openai
RA_OPENAI_BASE_URL=http://localhost:11434/v1
OPENAI_API_KEY=ollama
RA_MODEL=qwen2.5vl
```

A Databricks Model Serving endpoint, after `databricks auth login`:

```bash
RA_EXTRACTOR=databricks
DATABRICKS_HOST=https://<workspace>.cloud.databricks.com
RA_SERVING_ENDPOINT=databricks-claude-sonnet-4-5
```

Any other OpenAI-compatible server works the same way: vLLM, LiteLLM or Azure OpenAI via
`RA_OPENAI_BASE_URL`. The model must accept images and structured output (JSON schema).

**3. Restart the app** so it reads `.env`. The sidebar now shows your extractor and model instead of
`fixture`:

```bash
make app
```

**4. Upload a receipt** in the *Submit* tab (PNG, JPG, WEBP or PDF). Pick the purpose, or leave it on
*Auto-detect the purpose*. You can also submit from the CLI:

```bash
uv run receipt-analyzer submit ~/Downloads/receipt.jpg --user jana
```

Add `--policy business-trip-hotel` to check against one policy only.

**5. Re-run receipts you uploaded before.** A receipt that came back `EXTRACTION_NOT_PARSABLE` waits in
the *Review queue*. Press **🔁 Re-run model** there, or use the CLI with the id from the *Receipts*
tab:

```bash
uv run receipt-analyzer reprocess <receipt-id> --user jana
```

The extraction is only half of the result: the rules then check the date, receipt type and items
against [`config/policies.yaml`](config/policies.yaml). When no specific policy accepts a receipt, the
default policy `general-expenses` decides: it ignores dates and only checks the items, so a restaurant
receipt from 2014 with a cheeseburger is `auto_validated` (finding `DEFAULT_POLICY`), while a beer
alone is not paid. To check against your own dates and receipt types, add a policy
([docs/policies.md](docs/policies.md)).

More in [docs/usage.md](docs/usage.md): the app tabs, every API endpoint, the CLI and SQL on the output
tables.

---

## Deploy on Databricks

Everything Databricks-specific is one [Asset Bundle](databricks.yml) with notebooks in
[`databricks/notebooks/`](databricks/notebooks). Locally and on Databricks it is the same package, the
same SQL and the same rules; only the engine changes.

| | Local | Databricks |
|---|---|---|
| Tables | DuckDB file | Delta tables in `<catalog>.<schema>` (Unity Catalog) |
| Receipt files | `data/landing/` | managed volume `/Volumes/<catalog>/<schema>/landing` |
| Vision LLM | OpenAI-compatible API | Model Serving endpoint |
| Async processing | worker thread / `make worker` | job `receipt_processing`, **file-arrival trigger** |
| Actions (cron) | `make dispatch` / system cron | job `receipt_actions`, **every 5 minutes**, secrets from a secret scope |
| UI | `make app` | Databricks App `receipt-analyzer` with SSO |

### 1. Prerequisites

* A workspace with Unity Catalog, and a catalog you can create a schema in. **Databricks Free
  Edition works**: it has the `workspace` catalog and the *Serverless Starter Warehouse* the bundle
  looks up.
* A **vision-capable** serving endpoint: a Foundation Model API model that accepts images, or an external
  model (OpenAI, Anthropic, Azure OpenAI). See which ones your workspace has with
  `databricks serving-endpoints list`.
* A SQL warehouse for the app.
* The Databricks CLI, logged in:

```bash
databricks auth login --host https://<your-workspace>
```

### 2. Deploy

```bash
make bundle-deploy TARGET=dev
```

This deploys:

- the schema and the landing volume,
- the processing job (setup → LLM + rules → silver → gold → data quality),
- the actions job,
- an optional AI Functions batch job,
- the app.

**Catalog and model.** `make` asks your workspace and picks both; the first two lines of the output
show the choice.

- Catalog: `workspace` (Free Edition and workspaces created with Unity Catalog enabled), else `main`
  (older workspaces), else the first other catalog you can see.
- Serving endpoint: the best vision-capable model on offer: Claude Sonnet, then GPT-5, Gemini, Claude
  Haiku or Opus, Llama 4 Maverick, Gemma 3. Text-only models are skipped.

Choose yourself with `make bundle-deploy CATALOG=finance SERVING_ENDPOINT=<endpoint>`, or pass bundle
variables directly: `databricks bundle deploy -t dev --var catalog=finance --var serving_endpoint=<endpoint>`.
If no vision model is found, the deploy stops at the app with `Endpoint ... does not exist`; then
create an external model endpoint (OpenAI, Anthropic) in *Serving* and pass its name.

If a deploy stopped halfway, run it again: the bundle only creates what is missing. If the app
creation timed out (`504 DEADLINE_EXCEEDED`) and the next deploy reports that the app already exists,
link the existing app to the bundle with
`databricks bundle deployment bind receipt_app <app-name> -t dev`, or delete it in *Compute → Apps*.

### 3. Create the tables and start the app

```bash
make run-processing
```

```bash
make run-app
```

Run them in this order: the processing job's setup task creates the tables and grants the app's service
principal access to the schema and the landing volume. If you start the app first, it stops with
`PERMISSION_DENIED ... does not have CREATE TABLE`; run `make run-processing` and restart the app.

### 4. Connect the actions

Put endpoint URLs and tokens into a secret scope. The actions job exports them as environment variables
for [`config/actions.yaml`](config/actions.yaml):

```bash
databricks secrets create-scope receipt-analyzer
```

```bash
databricks secrets put-secret receipt-analyzer PAYOUT_URL --string-value https://payments.example.com/api/payouts
```

```bash
databricks secrets put-secret receipt-analyzer PAYOUT_TOKEN
```

### 5. Grant access

The app needs nothing manual: the setup task in step 3 grants its service principal access to the schema
and the volume, and `USE CATALOG` when you own the catalog (on Free Edition all users have it already).
Grant your consumers `SELECT` on the `gold_*` tables. In `dev` the schema is called
`dev_<your_user>_receipts` (see below).

`dev` runs in development mode, with prefixed names and paused triggers. Use `TARGET=prod` for the real
thing. Permissions, the Python runtime, latency options and cost notes are in
[docs/databricks.md](docs/databricks.md).

> The bundle is complete but has not been deployed from this repository's CI, which has no workspace.
> Run `make bundle-validate TARGET=dev` against yours first.

### 6. Remove it again

```bash
make take-down TARGET=dev
```

This deletes the app, the jobs, the uploaded bundle files, and the schema with **all tables and
receipts** in it, including the landing volume. It shows the schema name and asks you to type the
target name first; `AUTO_APPROVE=1` skips the question, for CI. Secret scopes you created in step 4
stay.

---

## Plug it into your workflow

| Your side | How it connects |
|---|---|
| Expense portal, ERP, mobile app | `POST /receipts`, then the decision in the response (sync) or `GET /receipts/{id}` (async) |
| Mailbox, SFTP, scanner | drop files into the volume's `inbox/`; the file-arrival job picks them up |
| Payout service | webhook on `auto_validated` / `manual_validated` with `eligible_amount` and an `Idempotency-Key` |
| Slack, Teams, ticketing | webhook on `manual_validation_needed` and the rejections |
| Existing Databricks workflow | `kind: databricks_job` calls `jobs.run_now` with the decision as job parameters |
| BI and controlling | contract-backed `gold_*` tables in Unity Catalog |

The webhook body with examples, the delivery guarantees and how to bring your own model are in
[docs/integration.md](docs/integration.md).

## Documentation

| | |
|---|---|
| [Integration](docs/integration.md) | inputs, webhooks and their payload, Databricks jobs, output tables, own models |
| [Usage](docs/usage.md) | Streamlit app, REST API, CLI, SQL on the output ports |
| [Policies](docs/policies.md) | what a receipt is valid for, every rule and finding code, changing policies safely |
| [Architecture](docs/architecture.md) | medallion layers, status machine, transactional outbox, sync vs. async |
| [Databricks](docs/databricks.md) | bundle resources, permissions, secrets, runtime, latency and cost |
| [Operations](docs/operations.md) | statuses, the dispatcher, worker, monitoring, data protection |
| [Data product](docs/data-product.md) | product card, ports and contracts, Data QoS, roles and RACI, lifecycle and roadmap |
| [ADR 0001](docs/adr/0001-llm-extraction-with-deterministic-rules.md) | vision LLM vs. OCR and classical ML, with the numbers |
| [Development](docs/development.md) | setup, checks, Spark tests, repository layout, versioning rules |

## Tech stack

Python 3.14 · uv · pydantic · DuckDB · sqlglot · Databricks (Unity Catalog, Model Serving, Jobs, Apps,
Asset Bundles, Delta) · OpenAI-compatible vision LLMs · Streamlit · FastAPI · Typer · PyMuPDF · pytest ·
ruff · mypy (strict) · GitHub Actions

The data product concepts follow *Building Data Products* by Jean-Georges Perrin (O'Reilly) and the Bitol
standards [ODPS](https://bitol-io.github.io/open-data-product-standard/) and
[ODCS](https://bitol-io.github.io/open-data-contract-standard/).

## License

[MIT](LICENSE) © Sebastian Messingfeld
