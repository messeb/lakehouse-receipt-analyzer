# Changelog

All notable changes to this data product. Format: [Keep a Changelog](https://keepachangelog.com/),
versioning: [SemVer](https://semver.org/).

## [Unreleased]

### Fixed

- Databricks bundle: `value_from` for the app's resource-backed environment variables (`valueFrom` was ignored),
  no more sync excludes that match nothing, and the landing volume is created before the processing job's
  file-arrival trigger. Jobs and the app refer to the schema and volume as bundle resources, so they use the
  prefixed schema name in `dev` mode (`dev_<user>_receipts`).
- The app's service principal gets its schema and volume grants from the processing job's setup task instead of
  manual `GRANT` statements (`PERMISSION_DENIED ... CREATE TABLE` at app start).
- Databricks bundle works on Free Edition: the default catalog is `workspace`, and `make bundle-deploy` detects
  the catalog (`workspace` or `main`) and the best vision-capable serving endpoint the workspace offers
  (override with `CATALOG=<name>` and `SERVING_ENDPOINT=<name>`).

### Added

- docs/integration.md documents the webhook request: headers, every body field, and captured example bodies
  for each action and status.
- Default policy `general-expenses` (`default: true`, `check_dates: false`): auto-detect falls back to it when no
  other policy accepts a receipt. It ignores dates and only checks the items; decisions carry the finding
  `DEFAULT_POLICY`. Policies `2026.12.1`, rules `2026.12.1`.
- `make run-app` starts the Databricks App.
- `make take-down` removes everything from Databricks again: the app, the jobs, the files, and the schema with
  all tables and the landing volume. It asks for confirmation (`AUTO_APPROVE=1` skips it).

## [0.1.0] - 2026-12-08

### Added

- Receipt upload via Streamlit, REST API and CLI, with direct (sync) and async processing.
- Vision-LLM extraction with strict JSON schema; works with OpenAI-compatible APIs and Databricks Model Serving.
  Includes an offline fixture extractor.
- Lexicon enrichment and a versioned policy rules engine: time ranges, specific groceries, hotel stays.
- Status workflow: `in_progress`, `auto_validated`, `manual_validation_needed`, `manual_validated`,
  `auto_rejected`, `manual_rejected`. Includes event log, optimistic locking and leases.
- Action dispatcher (cron) for HTTP endpoints, Databricks jobs and logs, with idempotency and retries.
- Medallion layers (bronze, ops, silver, gold) on DuckDB and Databricks from one SQL source.
- Data QoS checks; ODPS descriptor; ODCS contracts; discovery, observability and control ports.
- Databricks Asset Bundle: schema, volume, file-arrival processing job, actions job, AI Functions batch job, App.
- Synthetic sample receipts, an extractor benchmark, and a classical-ML baseline comparison.
