# Databricks notebook source
# MAGIC %md
# MAGIC # 00 · Setup
# MAGIC Creates the bronze and operational tables (idempotent) and grants the Databricks App's service principal
# MAGIC access to the schema and the landing volume. Schema and landing volume are bundle resources.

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

from receipt_analyzer.storage.repository import OPERATIONAL_TABLES

service.repo.init_schema()  # build_spark_service already did; explicit for readability
display(
    spark.createDataFrame(
        [(t, spark.catalog.tableExists(f"{CATALOG}.{SCHEMA}.{t}")) for t in OPERATIONAL_TABLES],
        "table string, exists boolean",
    )
)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Grant the app access
# MAGIC The app runs as its own service principal. This task runs as the schema owner, so it can grant it table
# MAGIC and volume access (idempotent). Skipped when `app_name` is empty or the app does not exist yet.

# COMMAND ----------

from databricks.sdk import WorkspaceClient
from databricks.sdk.errors import NotFound

dbutils.widgets.text("app_name", "", "Databricks App to grant access ('' = skip)")
APP_NAME = dbutils.widgets.get("app_name").strip()


def q(*parts: str) -> str:
    return ".".join(f"`{p.replace('`', '``')}`" for p in parts)


principal = None
if APP_NAME:
    try:
        principal = WorkspaceClient().apps.get(APP_NAME).service_principal_client_id
    except NotFound:
        print(f"App {APP_NAME!r} not found; deploy it, then run this job again to grant access.")

if principal:
    grants = [
        (f"GRANT USE SCHEMA, SELECT, MODIFY, CREATE TABLE ON SCHEMA {q(CATALOG, SCHEMA)} TO `{principal}`", True),
        (f"GRANT READ VOLUME, WRITE VOLUME ON VOLUME {q(CATALOG, SCHEMA, VOLUME)} TO `{principal}`", True),
        # Needs ownership or MANAGE on the catalog. Often already granted to all users (e.g. Free Edition).
        (f"GRANT USE CATALOG ON CATALOG {q(CATALOG)} TO `{principal}`", False),
    ]
    for statement, required in grants:
        try:
            spark.sql(statement)
            print(f"ok    {statement}")
        except Exception as exc:  # report every failed grant, fail only on the required ones
            if required:
                raise
            print(f"skip  {statement}\n      {type(exc).__name__}: {str(exc).splitlines()[0]}")
