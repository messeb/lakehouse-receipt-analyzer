# Databricks notebook source
# MAGIC %md
# MAGIC # 10 · Batch extraction with Databricks AI Functions (alternative, SQL-only path)
# MAGIC
# MAGIC The main path calls a vision model per receipt from Python (`01_process_receipts`). For large backfills or a
# MAGIC model comparison, Databricks can do the same in pure SQL:
# MAGIC
# MAGIC 1. `ai_parse_document(content)` turns PDFs and images into text/layout (document AI, no prompt needed).
# MAGIC 2. `ai_query(endpoint, prompt, responseFormat => <JSON schema>)` turns the text into the **same**
# MAGIC    `ReceiptExtraction` JSON the Python extractor produces (the schema is generated from the pydantic model).
# MAGIC
# MAGIC The result lands in `ai_receipt_extractions` and is compared with the latest production extraction per file.
# MAGIC Requirements: serverless or DBR with AI Functions enabled in your region; check the current Databricks docs for
# MAGIC `ai_parse_document` availability and output format in your workspace.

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

import json

from receipt_analyzer.extraction.openai_compatible import load_prompt, response_schema

dbutils.widgets.text("text_endpoint", ENDPOINT, "Text LLM endpoint for ai_query")
text_endpoint = dbutils.widgets.get("text_endpoint").strip()
response_format = json.dumps(
    {"type": "json_schema", "json_schema": {"name": "receipt_extraction", "schema": response_schema(), "strict": True}}
)
prompt_prefix = load_prompt() + "\n\nThe receipt was converted to text. Receipt text:\n"

spark.sql(
    f"""
    CREATE OR REPLACE TABLE ai_receipt_extractions AS
    WITH files AS (
      SELECT regexp_replace(path, '^dbfs:', '') AS file_uri, content
      FROM read_files('{settings.volume_path}', format => 'binaryFile', recursiveFileLookup => true)
      WHERE path RLIKE '(?i)\\\\.(png|jpe?g|webp|pdf)$'
    ),
    parsed AS (
      SELECT file_uri, ai_parse_document(content) AS doc FROM files
    ),
    texts AS (
      SELECT file_uri,
             concat_ws('\\n', transform(try_cast(doc:document:elements AS ARRAY<VARIANT>),
                                        e -> try_cast(e:content AS STRING))) AS receipt_text
      FROM parsed
    )
    SELECT file_uri,
           receipt_text,
           ai_query(:endpoint, concat(:prompt, receipt_text), responseFormat => :response_format) AS payload_json,
           current_timestamp() AS extracted_at
    FROM texts
    """,
    args={"endpoint": text_endpoint, "prompt": prompt_prefix, "response_format": response_format},
)

# COMMAND ----------

# MAGIC %md ## Compare with the production extraction (vision model)

# COMMAND ----------

display(
    spark.sql(
        """
        SELECT u.file_name,
               get_json_object(a.payload_json, '$.receipt_type')  AS ai_functions_type,
               r.receipt_type                                       AS vision_type,
               CAST(get_json_object(a.payload_json, '$.total_amount') AS DECIMAL(12, 2)) AS ai_functions_total,
               r.total_amount                                       AS vision_total,
               get_json_object(a.payload_json, '$.purchase_date')  AS ai_functions_date,
               r.purchase_date                                      AS vision_date
        FROM ai_receipt_extractions a
        JOIN bronze_receipt_uploads u ON u.file_uri = a.file_uri
        LEFT JOIN silver_receipts r ON r.receipt_id = u.receipt_id
        ORDER BY u.uploaded_at DESC
        """
    )
)
