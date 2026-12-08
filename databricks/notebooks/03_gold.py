# Databricks notebook source
# MAGIC %md
# MAGIC # 03 · Gold
# MAGIC Runs `src/receipt_analyzer/sql/gold/*.sql`: the output ports `gold_receipts`, `gold_daily_kpis`, `gold_review_queue`, ...

# COMMAND ----------

# MAGIC %pip install -q --ignore-requires-python ../..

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
