# Databricks notebook source
# MAGIC %md
# MAGIC # 04 · Data quality
# MAGIC Runs `receipt_analyzer.quality.CHECKS`, appends to `ops_data_quality_results` and fails the job on `error` checks.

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

from receipt_analyzer.quality import failed_errors, run_checks

results = run_checks(service.repo.engine)
display(
    spark.createDataFrame(
        [(r.name, r.dimension, r.severity, r.ok, r.observed) for r in results],
        "check string, dimension string, severity string, ok boolean, observed string",
    )
)
failed = failed_errors(results)
if failed:
    raise AssertionError("data quality failed: " + ", ".join(f"{r.name}={r.observed}" for r in failed))
