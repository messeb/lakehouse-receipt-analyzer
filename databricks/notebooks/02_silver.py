# Databricks notebook source
# MAGIC %md
# MAGIC # 02 · Silver
# MAGIC Runs `src/receipt_analyzer/sql/silver/*.sql` (the same files the local DuckDB pipeline runs).

# COMMAND ----------

# MAGIC %pip install -q --ignore-requires-python ../..

# COMMAND ----------

dbutils.library.restartPython()

# COMMAND ----------

# MAGIC %run ./_common

# COMMAND ----------

from receipt_analyzer.pipeline import build_layers

results = build_layers(service.repo.engine, layers=("silver",))
display(
    spark.createDataFrame([(r.table, r.rows, r.seconds) for r in results], "table string, rows long, seconds double")
)
