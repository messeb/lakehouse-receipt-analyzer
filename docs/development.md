# Development


```bash
make setup        # uv sync --all-extras, pre-commit install
```

```bash
make check        # ruff + ruff format --check + mypy --strict + pytest (coverage)
```

```bash
make test-spark   # Databricks code path on local Spark + Delta (Java 17+)
```

```bash
make samples      # regenerate the synthetic receipts
```

The stack:

- **uv**, with a lockfile, dependency groups and extras (`app`, `api`, `databricks`, `ml`, `all`)
- Python 3.14 only. The shared code also stays syntax-compatible with the Databricks runtimes (Python 3.11 and 3.12); CI compiles it with both
- `src/` layout and hatchling
- ruff and strict mypy
- pytest, with about 90 % coverage
- pre-commit
- GitHub Actions: lint and types, tests, a Spark + Delta job and a build
- Dependabot: one weekly pull request for every dependency (uv, the app's `requirements.txt`, GitHub Actions, pre-commit hooks)

All settings are environment variables with the `RA_` prefix; see [`.env.example`](../.env.example) and
[`settings.py`](../src/receipt_analyzer/settings.py).

When you change behaviour, bump the version that belongs to it:

| Change | Bump |
|---|---|
| prompt | `PROMPT_VERSION` |
| rules | `RULES_VERSION` |
| policies | `version` in `policies.yaml` |
| output schemas | contract version |

The PR template asks for this; see [CONTRIBUTING.md](../CONTRIBUTING.md).


## Repository layout

```
├── src/receipt_analyzer/        the product's code (one package for local and Databricks)
│   ├── models.py  status.py     receipt schema, statuses, state machine
│   ├── extraction/              LLM extractor (OpenAI-compatible / Databricks), fixture, prompt
│   ├── categorize.py rules.py   lexicon enrichment, policy rules → decision
│   ├── service.py               submit / process / review / appeal / reprocess
│   ├── actions.py               status-driven action dispatcher (cron)
│   ├── storage/                 SQL engines (DuckDB, SQL warehouse, Spark), blob stores, repository
│   ├── sql/{ddl,silver,gold}/   Databricks SQL, single source of truth
│   ├── pipeline.py quality.py   medallion build, Data QoS checks
│   ├── api.py cli.py            REST API + management ports, CLI
│   └── samples.py benchmark.py ml.py
├── app/                         Streamlit app (local + Databricks App)
├── config/                      policies.yaml, actions.yaml, actions.demo.yaml
├── product/                     ODPS descriptor + ODCS contracts
├── databricks/notebooks/        job tasks (setup, process, silver, gold, DQ, dispatch, AI Functions)
├── databricks.yml               Databricks Asset Bundle
├── samples/                     synthetic receipts (ground truth embedded) + labelled item lines
├── docs/                        architecture, ADRs, Databricks, operations
└── tests/                       pytest (DuckDB) + Spark/Delta parity tests
```
