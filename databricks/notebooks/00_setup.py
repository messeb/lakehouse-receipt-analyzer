# Databricks notebook source
# MAGIC %md
# MAGIC # 00 · Setup
# MAGIC Creates the bronze and operational tables (idempotent). Schema and landing volume are bundle resources.

# COMMAND ----------

# MAGIC %pip install -q --ignore-requires-python ../..

# COMMAND ----------

dbutils.library.restartPython()

# COMMAND ----------

# MAGIC %run ./_common

# COMMAND ----------

from receipt_analyzer.storage.repository import OPERATIONAL_TABLES

service.repo.init_schema()  # build_spark_service already did; explicit for readability
display(
    spark.createDataFrame(
        [(t, spark.catalog.tableExists(f"{CATALOG}.{SCHEMA}.{t}")) for t in OPERATIONAL_TABLES],
        "table string, exists boolean",
    )
)
