# Databricks notebook source
# MAGIC %md
# MAGIC # 01 · Process receipts (async path)
# MAGIC
# MAGIC Triggered by **file arrival** on the landing volume (and runnable on demand with a `receipt_id`).
# MAGIC
# MAGIC 1. Registers files that were dropped into the volume directly (`/Volumes/<catalog>/<schema>/landing/inbox/`)
# MAGIC    and are not yet in `bronze_receipt_uploads` (batch channel: SFTP, email-to-volume, ...).
# MAGIC 2. Processes every `in_progress` receipt without an active lease: LLM extraction via Model Serving,
# MAGIC    lexicon enrichment, policy rules, decision, status change. Same code as the local worker.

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

dbutils.widgets.text("receipt_id", "", "Process only this receipt (optional)")
dbutils.widgets.text("inbox_policy_id", "", "Policy for files dropped into the inbox (empty = auto)")

import mimetypes
from pathlib import Path

from receipt_analyzer.extraction.base import SUPPORTED_TYPES
from receipt_analyzer.models import ProcessingMode

inbox = Path(settings.volume_path) / "inbox"
registered = []
if inbox.exists():
    for path in sorted(p for p in inbox.iterdir() if p.is_file()):
        ctype = mimetypes.guess_type(path.name)[0]
        if ctype not in SUPPORTED_TYPES:
            continue
        result = service.submit(
            path.read_bytes(),
            path.name,
            ctype,
            submitted_by="volume-inbox",
            policy_id=dbutils.widgets.get("inbox_policy_id").strip() or None,
            mode=ProcessingMode.ASYNC,
            source="volume",
        )
        path.rename(path.with_name(f".done__{path.name}"))  # keep the original, hide it from the next run
        registered.append((path.name, result.receipt_id))
print(f"registered {len(registered)} file(s) from the inbox")

# COMMAND ----------

only = dbutils.widgets.get("receipt_id").strip()
if only:
    decision = service.process(only)
    processed = [(only, decision.outcome.value if decision else "skipped")]
else:
    processed = service.process_pending(limit=500)

display(spark.createDataFrame(processed or [("-", "nothing to do")], "receipt_id string, outcome string"))
