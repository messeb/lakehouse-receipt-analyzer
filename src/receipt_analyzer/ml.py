"""Classical ML baseline for item categorization (optional `ml` extra).

Compares the keyword lexicon with a character n-gram TF-IDF + logistic regression model
(robust to German compounds and OCR typos) using stratified cross-validation. Labels can come
from `samples/item_categories.csv` or, in production, from manually validated receipts
(`silver_receipt_items` joined with `gold_receipts` where `status = 'manual_validated'`).
"""

from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path
from typing import Any

from .categorize import categorize_text
from .models import ItemCategory


def load_labelled(path: str | Path) -> tuple[list[str], list[str]]:
    with Path(path).open(encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r["description"].strip()]
    for r in rows:
        ItemCategory(r["category"])  # validate labels
    return [r["description"] for r in rows], [r["category"] for r in rows]


def build_model() -> Any:
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline

    return make_pipeline(
        TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), lowercase=True, sublinear_tf=True),
        LogisticRegression(max_iter=2000, C=10.0),
    )


def compare_categorizers(path: str | Path, folds: int = 5, seed: int = 42) -> dict[str, Any]:
    from sklearn.metrics import accuracy_score, f1_score
    from sklearn.model_selection import StratifiedKFold, cross_val_predict

    texts, labels = load_labelled(path)
    lexicon = [(categorize_text(t) or ItemCategory.OTHER).value for t in texts]
    min_class = min(Counter(labels).values())
    splits = max(2, min(folds, min_class))
    predicted = cross_val_predict(
        build_model(), texts, labels, cv=StratifiedKFold(n_splits=splits, shuffle=True, random_state=seed)
    )
    combined = [lx if lx != ItemCategory.OTHER.value else ml for lx, ml in zip(lexicon, predicted, strict=True)]
    return {
        "samples": len(texts),
        "classes": len(set(labels)),
        "cv_folds": splits,
        "lexicon": {
            "accuracy": round(accuracy_score(labels, lexicon), 3),
            "macro_f1": round(f1_score(labels, lexicon, average="macro", zero_division=0), 3),
            "coverage": round(sum(1 for x in lexicon if x != ItemCategory.OTHER.value) / len(texts), 3),
        },
        "tfidf_logreg": {
            "accuracy": round(accuracy_score(labels, predicted), 3),
            "macro_f1": round(f1_score(labels, predicted, average="macro", zero_division=0), 3),
        },
        "lexicon_then_model": {
            "accuracy": round(accuracy_score(labels, combined), 3),
            "macro_f1": round(f1_score(labels, combined, average="macro", zero_division=0), 3),
        },
        "errors_lexicon_then_model": [
            {"text": t, "label": y, "predicted": p} for t, y, p in zip(texts, labels, combined, strict=True) if y != p
        ][:20],
    }
