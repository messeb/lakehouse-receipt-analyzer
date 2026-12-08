# Databricks notebook source
# MAGIC %md
# MAGIC # 04 · Data quality
# MAGIC Runs `receipt_analyzer.quality.CHECKS`, appends to `ops_data_quality_results` and fails the job on `error` checks.

# COMMAND ----------

# MAGIC %pip install -q --ignore-requires-python ../..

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
