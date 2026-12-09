# Databricks notebook source
# MAGIC %md
# MAGIC # 03 · Gold
# MAGIC Runs `src/receipt_analyzer/sql/gold/*.sql`: the output ports `gold_receipts`, `gold_daily_kpis`, `gold_review_queue`, ...

# COMMAND ----------

# Install this repository's package into the notebook's Python environment. pip runs quietly and its
# output appears only if the install fails; the `%pip` magic would always print a restart hint, even
# though the next cell restarts Python anyway. --ignore-requires-python: see docs/databricks.md.
import subprocess
import sys

_cmd = [sys.executable, "-m", "pip", "install", "--quiet", "--ignore-requires-python", "../.."]
_pip = subprocess.run(_cmd, capture_output=True, text=True, check=False)  # noqa: S603 - fixed command
if _pip.returncode:
    raise RuntimeError(f"pip install failed:\n{_pip.stdout}\n{_pip.stderr}")

# COMMAND ----------

dbutils.library.restartPython()

# COMMAND ----------

# MAGIC %run ./_common

# COMMAND ----------

from receipt_analyzer.pipeline import build_layers

results = build_layers(service.repo.engine, layers=("gold",))
display(
    spark.createDataFrame([(r.table, r.rows, r.seconds) for r in results], "table string, rows long, seconds double")
)
