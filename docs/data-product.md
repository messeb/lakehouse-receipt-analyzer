# The data product

The Receipt Analyzer follows the data product model of Jean-Georges Perrin's *Building Data Products*.
It combines Bitol [ODPS](https://bitol-io.github.io/open-data-product-standard/) (the product descriptor) and
[ODCS](https://bitol-io.github.io/open-data-contract-standard/) (one data contract per port), management ports for
discovery, observability and control, Data QoS checks, and a lifecycle. The guiding rule is *automation proposes,
humans approve the irreversible*.

## Product card

| | |
|---|---|
| **ID / name** | `receipt-analyzer` / Receipt Analyzer |
| **Version** | 0.1.0 ([ODPS v1.1.0](../product/odps.yaml)) |
| **Status** | `draft`: usable for pilots, don't depend on it in production yet |
| **Domain** | finance-expenses |
| **Owner** | @messeb (data product owner) |
| **Purpose** | Turn uploaded receipts into trustworthy reimbursement decisions: valid for which purpose, how much to pay automatically, what needs a human |
| **Input port** | `receipt-uploads`: Streamlit / Databricks App, `POST /receipts`, landing volume `inbox/` |
| **Output ports** | `receipts` (`gold_receipts`), `status-events` (event log + webhooks), `kpis` (`gold_daily_kpis`, `gold_policy_kpis`, …) |
| **Management ports** | discovery `/products` `/contracts` · observability `/quality` `/service-levels` `/user-activities` · control `/pipelines/{worker,dispatch,medallion}/run` |
| **Backends** | local: DuckDB + files · Databricks: Delta tables in Unity Catalog, volume, Model Serving, Jobs, App |
| **Limitations** | Extraction quality depends on the vision model and the photo. Low confidence, high amounts and unknown items always go to a human. The policies in `config/policies.yaml` are examples |
| **Support** | [GitHub issues](https://github.com/messeb/2026-12-08-receipt-analyzer-data-product/issues) |

## Ports and contracts

| Port | Kind | Contract | Tables / interface |
|---|---|---|---|
| `receipt-uploads` | input | [receipt-uploads.odcs.yaml](../product/contracts/receipt-uploads.odcs.yaml) | files + `bronze_receipt_uploads` |
| `receipts` | output | [receipt-decisions.odcs.yaml](../product/contracts/receipt-decisions.odcs.yaml) | `gold_receipts`, `gold_review_queue` |
| `status-events` | output | [receipt-status-events.odcs.yaml](../product/contracts/receipt-status-events.odcs.yaml) | `ops_receipt_status_events` + webhooks |
| `kpis` | output | [receipt-kpis.odcs.yaml](../product/contracts/receipt-kpis.odcs.yaml) | `gold_daily_kpis`, `gold_policy_kpis`, `gold_finding_counts`, `gold_category_spend` |

The ODCS contracts are the promise to consumers. They define the schema, quality rules, classification
(`submitted_by` is confidential) and SLAs. They follow SemVer: adding a column is a minor bump; renaming or
removing one is a **major** bump, with a deprecation period for the old version.

**Medallion layers:**

| Layer | Tables |
|---|---|
| bronze | raw uploads and model answers, append-only |
| ops | the workflow's system of record: state, events, decisions, action runs, DQ results |
| silver | latest extraction, typed; items exploded |
| gold | the output ports |

All SQL is in [`src/receipt_analyzer/sql/`](../src/receipt_analyzer/sql), written once in Databricks SQL and
transpiled to DuckDB with sqlglot.

## Data QoS: quality and service levels

Quality checks ([`quality.py`](../src/receipt_analyzer/quality.py)) run after every pipeline run:

- with `receipt-analyzer quality`,
- in the Databricks job task `data_quality`,
- through `GET /quality`.

Results are stored in `ops_data_quality_results`.

| Check | Dimension | Severity |
|---|---|---|
| every upload has a status | completeness | error |
| only known status values | validity | error |
| state version = number of events | consistency | error |
| `receipt_id` unique in gold | uniqueness | error |
| payable receipts have an amount > 0 | accuracy | error |
| no negative amounts | validity | error |
| eligible ≤ claimed | accuracy | warn |
| nothing stuck in `in_progress` > 30 min | timeliness | warn |
| no `dead` action runs | timeliness | warn |
| extraction error rate < 20 % | completeness | warn |

**Service levels** (contract `slaProperties`, measured at `GET /service-levels`):

| Service level | Target |
|---|---|
| upload → decision, direct mode | p95 30 s |
| upload → decision, async mode | p95 10 min |
| action dispatch cadence | 5 min |
| availability | 99.5 % |
| retention | 10 years (bookkeeping) |
| automation rate | tracked in `gold_daily_kpis`; target set by the product owner |

## Team, roles and RACI

| Role | Who (example) | Does |
|---|---|---|
| Data product owner | finance-expenses lead | owns purpose, policies, SLAs, lifecycle status; approves contract changes |
| Data engineer | platform team | pipelines, medallion, Databricks bundle, data quality, ports |
| Data scientist | ML team | prompt, model choice, benchmark, lexicon / future models |
| Finance reviewer | accounting | works the review queue (`manual_validated` / `manual_rejected`) |
| Submitter | any employee | uploads receipts, appeals rejections |
| Consumers | payout system, controlling, audit | read output ports, receive actions |

| Activity | Product owner | Data engineer | Data scientist | Finance reviewer | Consumers |
|---|---|---|---|---|---|
| Define / change policies | **A** | C | C | R | I |
| Change output contract (SemVer) | **A** | R | C | I | C |
| Pipelines, jobs, DQ checks | A | **R** | I | – | I |
| Prompt / model change + benchmark | A | C | **R** | I | I |
| Manual validation | A | – | – | **R** | I |
| Payout on `*_validated` | A | R (actions) | – | I | **R** (payout system) |
| Lifecycle (draft → active → deprecated) | **A/R** | C | C | I | I |

## Lifecycle and roadmap

Current status is **`draft`**. The path is:

```
proposed → draft → active → deprecated → retired
```

To reach `active`:

- [ ] Benchmark the production model on ≥ 200 real, anonymised receipts. Target: ≥ 95 % status accuracy,
      and zero false `auto_validated` decisions on blocked items.
- [ ] Payout and notification endpoints connected; actions disabled for anything not live.
- [ ] Deployed to a `prod` target; app access restricted; table grants for consumers.
- [ ] Retention job (contracts: 10 years) and PII handling signed off.
- [ ] SLOs measured for 4 weeks; the product owner sets the automation-rate target.

Ideas after that:

- active learning from manual decisions (`source = 'manual'` as labels)
- incremental `MERGE` or streaming tables for silver and gold at high volume
- an MCP server on the discovery port for AI agents
- multi-currency with FX rates
- OCR fallback for very poor photos
