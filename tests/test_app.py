"""Smoke test of the Streamlit app (renders all tabs on an empty local database)."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("streamlit")

from streamlit.testing.v1 import AppTest

from receipt_analyzer.runtime import default_service
from receipt_analyzer.settings import get_settings

ROOT = Path(__file__).resolve().parents[1]


def test_app_renders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("RA_EXTRACTOR", "fixture")
    monkeypatch.chdir(ROOT)
    get_settings.cache_clear()
    default_service.cache_clear()
    try:
        at = AppTest.from_file(str(ROOT / "app/app.py"), default_timeout=60).run()
        assert not at.exception, [e.value for e in at.exception]
        assert len(at.tabs) == 4
    finally:
        get_settings.cache_clear()
        default_service.cache_clear()
