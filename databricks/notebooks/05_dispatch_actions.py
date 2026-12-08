# Databricks notebook source
# MAGIC %md
# MAGIC # 05 · Dispatch actions (cron)
# MAGIC
# MAGIC Scheduled every 5 minutes by the `receipt_actions` job. Calls the endpoints configured in
# MAGIC `config/actions.yaml` for every current status event that has not been handled yet
# MAGIC (payout for `auto_validated` / `manual_validated`, notifications for review and rejection).
# MAGIC
# MAGIC Endpoint URLs and tokens come from a Databricks **secret scope** (widget `secret_scope`): every key in
# MAGIC the scope is exported as an environment variable, so `${PAYOUT_TOKEN}` in actions.yaml resolves to
# MAGIC the secret `PAYOUT_TOKEN`. Secrets are never printed.

# COMMAND ----------

# MAGIC %pip install -q --ignore-requires-python ../..

# COMMAND ----------

dbutils.library.restartPython()

# COMMAND ----------

# MAGIC %run ./_common

# COMMAND ----------

import os

dbutils.widgets.text("secret_scope", "receipt-analyzer", "Secret scope with endpoint URLs/tokens")
dbutils.widgets.dropdown("dry_run", "false", ["true", "false"], "Dry run")

scope = dbutils.widgets.get("secret_scope").strip()
try:
    for secret in dbutils.secrets.list(scope):
        os.environ[secret.key] = dbutils.secrets.get(scope, secret.key)
    print(f"loaded {len(dbutils.secrets.list(scope))} secret(s) from scope {scope}")
except Exception as exc:  # scope missing: only the defaults in actions.yaml apply
    print(f"secret scope {scope!r} not available: {type(exc).__name__}")

# COMMAND ----------

from receipt_analyzer.actions import ActionDispatcher, load_actions

dispatcher = ActionDispatcher(
    service.repo, load_actions(settings.actions_file), dry_run=dbutils.widgets.get("dry_run") == "true"
)
report = dispatcher.run_once(limit=1000)
print(dict(report.counts))
display(spark.createDataFrame(report.details or [{"action": "-", "receipt_id": "-", "result": "nothing to do"}]))
dead = sum(n for k, n in report.counts.items() if k.endswith(":dead"))
if dead:
    raise RuntimeError(f"{dead} action run(s) gave up; see ops_action_runs")
