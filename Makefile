# Receipt Analyzer: common tasks. `make help` lists them.
# Override variables on the command line, e.g. `make app RA_EXTRACTOR=openai`.

UV        ?= uv
RUN       := $(UV) run
TARGET    ?= dev
DATABRICKS ?= databricks
# Workspace-specific bundle variables, detected once and only by the bundle targets
# (databricks/detect.py). Override on the command line: CATALOG=<name> SERVING_ENDPOINT=<name>.
#   CATALOG           `workspace` (Free Edition, newer workspaces), else `main`, else the first other one
#   SERVING_ENDPOINT  the best vision-capable Foundation Model endpoint (Claude Sonnet, GPT-5, Gemini, ...)
detect     = $(shell $(DATABRICKS) $(1) list --output json 2>/dev/null | python3 databricks/detect.py $(2))
CATALOG          ?= $(eval CATALOG := $(call detect,catalogs,catalog))$(CATALOG)
SERVING_ENDPOINT ?= $(eval SERVING_ENDPOINT := $(call detect,serving-endpoints,serving-endpoint))$(SERVING_ENDPOINT)
BUNDLE_VARS = $(if $(CATALOG),--var="catalog=$(CATALOG)") \
              $(if $(SERVING_ENDPOINT),--var="serving_endpoint=$(SERVING_ENDPOINT)")

.DEFAULT_GOAL := help
.PHONY: help setup samples demo app api worker dispatch pipeline quality benchmark ml \
        test test-spark lint format typecheck check app-vendor bundle-validate bundle-deploy \
        run-processing run-app run-actions take-down clean

help: ## Show this help
	@awk 'BEGIN {FS = ":.*## "; printf "Usage: make <target> [VAR=value]\n\nTargets:\n"} \
	     /^[a-zA-Z_-]+:.*## / {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# --- local ---------------------------------------------------------------------------

setup: ## Install everything (all extras + dev tools) and the git hooks
	$(UV) sync --all-extras
	$(RUN) pre-commit install

samples: ## Regenerate the synthetic sample receipts in samples/receipts
	$(RUN) receipt-analyzer samples --out samples/receipts

demo: ## Offline end to end: samples → classify → silver/gold → actions → quality
	$(RUN) receipt-analyzer demo

app: ## Streamlit app on the local DuckDB (http://localhost:8501)
	$(RUN) streamlit run app/app.py

api: ## REST API + sidecar endpoints (http://localhost:8000/docs)
	$(RUN) receipt-analyzer serve-api --reload

worker: ## Process async uploads continuously
	$(RUN) receipt-analyzer worker --loop

dispatch: ## Call the action endpoints every 60 s (cron-like)
	$(RUN) receipt-analyzer dispatch --loop --interval 60

pipeline: ## Rebuild silver and gold
	$(RUN) receipt-analyzer pipeline

quality: ## Run the data quality checks
	$(RUN) receipt-analyzer quality

benchmark: ## Compare the configured extractor with the labelled samples
	$(RUN) receipt-analyzer benchmark

ml: ## Classical ML baseline vs. keyword lexicon for item categories
	$(RUN) receipt-analyzer train-categorizer

# --- quality -------------------------------------------------------------------------

test: ## Unit and integration tests with coverage
	$(RUN) pytest --cov --cov-report=term-missing:skip-covered

test-spark: ## Databricks code path on local Spark + Delta (needs Java 17+)
	$(UV) sync --all-extras --group spark
	$(RUN) pytest -m spark -q

lint: ## Ruff lint + format check
	$(RUN) ruff check .
	$(RUN) ruff format --check .

format: ## Auto-format and fix
	$(RUN) ruff format .
	$(RUN) ruff check --fix .

typecheck: ## mypy (strict) on the package
	$(RUN) mypy

check: lint typecheck test ## Everything CI runs

# --- Databricks ----------------------------------------------------------------------
# Auth: `databricks auth login --host <workspace-url>`; the bundle contains no host.

app-vendor: ## Copy the package and config into app/ for the Databricks App
	rm -rf app/receipt_analyzer app/config
	cp -R src/receipt_analyzer app/receipt_analyzer
	cp -R config app/config
	find app/receipt_analyzer -name __pycache__ -prune -exec rm -rf {} +

bundle-validate: app-vendor ## Validate the Databricks Asset Bundle (TARGET=dev|prod, CATALOG=, SERVING_ENDPOINT=)
	@echo "catalog:          $(or $(CATALOG),not detected - using the default in databricks.yml)"
	@echo "serving endpoint: $(or $(SERVING_ENDPOINT),no vision model found - using the default in databricks.yml)"
	$(DATABRICKS) bundle validate -t $(TARGET) $(BUNDLE_VARS)

bundle-deploy: bundle-validate ## Deploy schema, volume, jobs and app (TARGET=dev|prod, CATALOG=, SERVING_ENDPOINT=)
	$(DATABRICKS) bundle deploy -t $(TARGET) $(BUNDLE_VARS)

run-processing: ## Run the processing job once (worker → silver → gold → quality)
	$(DATABRICKS) bundle run -t $(TARGET) $(BUNDLE_VARS) receipt_processing

run-app: ## Start the Databricks App (deploys its source code)
	$(DATABRICKS) bundle run -t $(TARGET) $(BUNDLE_VARS) receipt_app

run-actions: ## Run the action dispatcher job once
	$(DATABRICKS) bundle run -t $(TARGET) $(BUNDLE_VARS) receipt_actions

# Removes the schema with every table in it first (the bundle only knows the schema, not the tables
# the jobs create), then everything the bundle deployed. Secret scopes you created stay.
take-down: app-vendor ## Remove everything from Databricks: app, jobs, schema with all data, volume, files (TARGET=dev|prod, AUTO_APPROVE=1)
	@schema=$$($(DATABRICKS) bundle summary -t $(TARGET) $(BUNDLE_VARS) --output json 2>/dev/null | python3 databricks/detect.py deployed-schema); \
	echo "Target $(TARGET): delete the app, the jobs, the uploaded files and"; \
	echo "  schema $${schema:-(not deployed)} with ALL tables and receipts in it. This cannot be undone."; \
	if [ "$(AUTO_APPROVE)" != "1" ]; then \
	  printf "Type the target name (%s) to continue: " "$(TARGET)"; read answer; \
	  [ "$$answer" = "$(TARGET)" ] || { echo "Aborted, nothing deleted."; exit 1; }; \
	fi; \
	if [ -n "$$schema" ]; then $(DATABRICKS) schemas delete "$$schema" --force || exit 1; fi; \
	$(DATABRICKS) bundle destroy -t $(TARGET) $(BUNDLE_VARS) --auto-approve

# --- housekeeping --------------------------------------------------------------------

clean: ## Remove caches and local data (data/, never samples/)
	rm -rf data .pytest_cache .ruff_cache .mypy_cache .coverage htmlcov dist build app/receipt_analyzer app/config spark-warehouse
	find . -path ./.venv -prune -o -type d -name __pycache__ -prune -exec rm -rf {} +
