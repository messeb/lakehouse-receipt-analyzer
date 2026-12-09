"""Workspace detection for the Databricks bundle (databricks/detect.py, used by the Makefile)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "databricks" / "detect.py"
_spec = importlib.util.spec_from_file_location("detect", SCRIPT)
assert _spec and _spec.loader
detect = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(detect)

FREE_EDITION = [
    {"name": "workspace", "catalog_type": "MANAGED_CATALOG"},
    {"name": "system", "catalog_type": "SYSTEM_CATALOG"},
    {"name": "samples", "catalog_type": "DELTASHARING_CATALOG"},
]
CLASSIC = [{"name": "hive_metastore"}, {"name": "main", "catalog_type": "MANAGED_CATALOG"}, {"name": "system"}]


def _endpoint(name: str, ready: str = "READY", task: str = "llm/v1/chat") -> dict[str, object]:
    return {"name": name, "state": {"ready": ready}, "task": task}


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (FREE_EDITION, "workspace"),
        (CLASSIC, "main"),
        ([*CLASSIC, {"name": "workspace", "catalog_type": "MANAGED_CATALOG"}], "workspace"),
        ([{"name": "finance", "catalog_type": "MANAGED_CATALOG"}, {"name": "system"}], "finance"),
        ({"catalogs": CLASSIC}, "main"),
        ([{"name": "system"}, {"name": "partner", "catalog_type": "DELTASHARING_CATALOG"}], None),
        ([], None),
    ],
)
def test_pick_catalog(payload: object, expected: str | None) -> None:
    assert detect.pick_catalog(payload) == expected


@pytest.mark.parametrize(
    ("endpoints", "expected"),
    [
        # newest Sonnet wins, whatever the naming scheme
        (
            [
                _endpoint("databricks-claude-3-7-sonnet"),
                _endpoint("databricks-claude-sonnet-4-5"),
                _endpoint("databricks-claude-sonnet-4"),
            ],
            "databricks-claude-sonnet-4-5",
        ),
        # a smaller catalog of models: Llama 4 Maverick and Gemma 3 are both vision-capable
        (
            [
                _endpoint("databricks-gte-large-en", task="llm/v1/embeddings"),
                _endpoint("databricks-meta-llama-3-3-70b-instruct"),
                _endpoint("databricks-gemma-3-12b"),
                _endpoint("databricks-llama-4-maverick"),
            ],
            "databricks-llama-4-maverick",
        ),
        ([_endpoint("databricks-gpt-5-nano"), _endpoint("databricks-gpt-5-mini")], "databricks-gpt-5-mini"),
        (
            [_endpoint("databricks-claude-sonnet-4-5", ready="NOT_READY"), _endpoint("databricks-gemma-3-12b")],
            "databricks-gemma-3-12b",
        ),
        # text-only models are not picked
        ([_endpoint("databricks-meta-llama-3-3-70b-instruct"), _endpoint("databricks-gpt-oss-120b")], None),
        ({"endpoints": [_endpoint("databricks-gemini-2-5-flash")]}, "databricks-gemini-2-5-flash"),
        ([], None),
    ],
)
def test_pick_serving_endpoint(endpoints: object, expected: str | None) -> None:
    assert detect.pick_serving_endpoint(endpoints) == expected


@pytest.mark.parametrize(
    ("summary", "expected"),
    [
        (
            {
                "resources": {
                    "schemas": {"receipts": {"name": "dev_jana_receipts", "id": "workspace.dev_jana_receipts"}}
                }
            },
            "workspace.dev_jana_receipts",
        ),
        # configured but never deployed: no id, nothing to delete
        ({"resources": {"schemas": {"receipts": {"catalog_name": "workspace", "name": "receipts"}}}}, None),
        ({"resources": {}}, None),
        ([], None),
    ],
)
def test_pick_deployed_schema(summary: object, expected: str | None) -> None:
    assert detect.pick_deployed_schema(summary) == expected


def _run(*args: str, stdin: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own script with the test interpreter
        [sys.executable, str(SCRIPT), *args], input=stdin, capture_output=True, text=True, check=False
    )


def test_cli_prints_the_pick_and_fails_quietly_without_one() -> None:
    ok = _run("catalog", stdin=json.dumps(FREE_EDITION))
    assert (ok.returncode, ok.stdout.strip()) == (0, "workspace")
    bad = _run("serving-endpoint", stdin="Error: not logged in")  # what the CLI prints when logged out
    assert (bad.returncode, bad.stdout) == (1, "")
    assert _run("tables", stdin="[]").returncode == 2
