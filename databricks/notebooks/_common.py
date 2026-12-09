# Databricks notebook source
# MAGIC %md
# MAGIC # Shared setup (included with `%run ./_common`)
# MAGIC
# MAGIC * Widgets `catalog`, `schema`, `landing_volume`, `serving_endpoint` (the jobs pass them as parameters).
# MAGIC * Builds `settings` and `service` (Spark for SQL, the volume's FUSE path for files, Model Serving for the LLM).
# MAGIC * The package itself is installed by the first cell of each notebook (`pip install ../..`, then a Python restart).

# COMMAND ----------

from pathlib import Path

dbutils.widgets.text("catalog", "workspace", "Catalog")
dbutils.widgets.text("schema", "receipts", "Schema")
dbutils.widgets.text("landing_volume", "landing", "Landing volume")
dbutils.widgets.text("serving_endpoint", "databricks-claude-sonnet-4-5", "Serving endpoint (vision LLM)")
dbutils.widgets.text("extractor", "databricks", "Extractor: databricks | fixture")

CATALOG = dbutils.widgets.get("catalog").strip()
SCHEMA = dbutils.widgets.get("schema").strip()
VOLUME = dbutils.widgets.get("landing_volume").strip()
ENDPOINT = dbutils.widgets.get("serving_endpoint").strip()
EXTRACTOR = dbutils.widgets.get("extractor").strip()

# The bundle deploys the repo; notebooks live in <root>/databricks/notebooks.
REPO_ROOT = str(Path.cwd().parent.parent.resolve())

from receipt_analyzer.runtime import build_spark_service
from receipt_analyzer.settings import Backend, Settings

spark.conf.set("spark.sql.session.timeZone", "UTC")
settings = Settings(
    backend=Backend.DATABRICKS,
    catalog=CATALOG,
    schema_name=SCHEMA,
    landing_volume=VOLUME,
    serving_endpoint=ENDPOINT,
    extractor=EXTRACTOR,
    policies_file=f"{REPO_ROOT}/config/policies.yaml",
    actions_file=f"{REPO_ROOT}/config/actions.yaml",
)
service = build_spark_service(spark, settings)
print(f"catalog={CATALOG} schema={SCHEMA} volume={settings.volume_path} extractor={EXTRACTOR} endpoint={ENDPOINT}")
