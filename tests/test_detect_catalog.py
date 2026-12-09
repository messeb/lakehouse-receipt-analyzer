"""Catalog detection for the Databricks bundle (databricks/detect_catalog.py, used by the Makefile)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "databricks" / "detect_catalog.py"
_spec = importlib.util.spec_from_file_location("detect_catalog", SCRIPT)
assert _spec and _spec.loader
detect_catalog = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(detect_catalog)

FREE_EDITION = [
    {"name": "workspace", "catalog_type": "MANAGED_CATALOG"},
    {"name": "system", "catalog_type": "SYSTEM_CATALOG"},
    {"name": "samples", "catalog_type": "DELTASHARING_CATALOG"},
]
CLASSIC = [{"name": "hive_metastore"}, {"name": "main", "catalog_type": "MANAGED_CATALOG"}, {"name": "system"}]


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
def test_pick(payload: object, expected: str | None) -> None:
    assert detect_catalog.pick(payload) == expected


def _run(stdin: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own script with the test interpreter
        [sys.executable, str(SCRIPT)], input=stdin, capture_output=True, text=True, check=False
    )


def test_cli_prints_the_catalog_and_fails_quietly_without_one() -> None:
    ok = _run(json.dumps(FREE_EDITION))
    assert (ok.returncode, ok.stdout.strip()) == (0, "workspace")
    bad = _run("Error: not logged in")  # what the CLI prints when you are not logged in
    assert (bad.returncode, bad.stdout) == (1, "")
