# Changelog

All notable changes to this data product. Format: [Keep a Changelog](https://keepachangelog.com/),
versioning: [SemVer](https://semver.org/).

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
