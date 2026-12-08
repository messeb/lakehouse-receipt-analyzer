from pathlib import Path

import pytest

pytest.importorskip("sklearn")

from receipt_analyzer.ml import compare_categorizers

ROOT = Path(__file__).resolve().parents[1]


def test_compare_categorizers_runs() -> None:
    report = compare_categorizers(ROOT / "samples/item_categories.csv")
    assert report["samples"] > 100
    assert 0 <= report["tfidf_logreg"]["accuracy"] <= 1
    assert report["lexicon"]["coverage"] > 0.8
