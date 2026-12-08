# Contributing

## Setup

```bash
make setup     # uv sync --all-extras + pre-commit hook
```

```bash
make check     # what CI runs: ruff, ruff format --check, mypy --strict, pytest with coverage
```

Optional: `make test-spark` runs the Databricks code path on local Spark + Delta. It needs Java 17+.

## Conventions

* Python 3.14 with full type hints (`mypy --strict`). Format and lint with ruff (line length 120).
* Write SQL once, in **Databricks SQL**, under `src/receipt_analyzer/sql/`. DuckDB gets the transpiled
  version. Use named `:params`, never string formatting of values.
* Tests run offline: use the `fixture` extractor and the synthetic samples. Never commit real receipts or
  personal data.
* Changes to a data product are versioned. Bump the version that belongs to your change:

  | You change | Bump | And |
  |---|---|---|
  | extraction prompt | `PROMPT_VERSION` | run `receipt-analyzer benchmark` against the real model |
  | rules (`rules.py`) | `RULES_VERSION` | add a case to `tests/test_rules.py` |
  | policies | `version` in `config/policies.yaml` | |
  | output table columns | contract `version` in `product/contracts/` | SemVer: removing or renaming a column is a major bump |
  | released behaviour | `version` in `pyproject.toml` and `product/odps.yaml` | add a `CHANGELOG.md` entry |

* Use Conventional Commit prefixes (`feat:`, `fix:`, `docs:`, `chore(deps):`) for commit messages.
