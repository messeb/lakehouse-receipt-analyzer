"""Offline extractor for demos and tests.

The synthetic sample receipts (`receipt-analyzer samples`) carry their ground truth inside
the file: as a PNG text chunk or in the PDF `subject` metadata. This extractor reads it back,
so the whole product (upload → classification → status → actions) runs without an LLM.
Any other file is answered with `NOT_PARSABLE`, which routes it to manual validation.
"""

from __future__ import annotations

import io
import time

from PIL import Image

from ..models import ExtractionResult, ExtractionRun, ReceiptExtraction
from .base import Document

GROUND_TRUTH_KEY = "receipt-analyzer:ground-truth"


def read_ground_truth(document: Document) -> str | None:
    if document.is_pdf:
        import pymupdf

        with pymupdf.open(stream=document.content, filetype="pdf") as pdf:
            subject = (pdf.metadata or {}).get("subject") or ""
        return subject if subject.startswith("{") else None
    try:
        with Image.open(io.BytesIO(document.content)) as img:
            text = getattr(img, "text", {}) or {}
            value = text.get(GROUND_TRUTH_KEY)
            return str(value) if value else None
    except OSError:
        return None


class FixtureExtractor:
    name = "fixture"

    def extract(self, document: Document) -> ExtractionRun:
        started = time.perf_counter()
        raw = read_ground_truth(document)
        if raw is None:
            extraction = ReceiptExtraction.empty(
                ExtractionResult.NOT_PARSABLE,
                notes="offline fixture extractor: no embedded ground truth; set RA_EXTRACTOR=openai or databricks",
            )
        else:
            extraction = ReceiptExtraction.model_validate_json(raw)
        return ExtractionRun(
            extraction=extraction,
            extractor=self.name,
            model="ground-truth",
            prompt_version=None,
            raw_response=raw,
            input_tokens=0,
            output_tokens=0,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
