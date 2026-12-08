from __future__ import annotations

import io
import json
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from receipt_analyzer.extraction import Document, FixtureExtractor, OpenAICompatibleExtractor
from receipt_analyzer.extraction.base import UnsupportedDocumentError
from receipt_analyzer.extraction.openai_compatible import _strip_fences, response_schema
from receipt_analyzer.models import ExtractionResult, ReceiptType
from receipt_analyzer.samples import build_samples, render


class FakeCompletions:
    def __init__(self, content: str | Exception) -> None:
        self.content = content
        self.kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        if isinstance(self.content, Exception):
            raise self.content
        message = SimpleNamespace(content=self.content)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message)], usage=SimpleNamespace(prompt_tokens=1200, completion_tokens=300)
        )


def fake_client(content: str | Exception) -> Any:
    completions = FakeCompletions(content)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions)), completions


def png() -> Document:
    buf = io.BytesIO()
    Image.new("RGB", (3000, 1000), "white").save(buf, format="PNG")
    return Document.from_upload(buf.getvalue(), "r.png")


def test_openai_extractor_parses_structured_output() -> None:
    truth = build_samples()[0].extraction
    client, completions = fake_client("```json\n" + truth.model_dump_json() + "\n```")
    run = OpenAICompatibleExtractor(client, "gpt-test").extract(png())
    assert run.error is None
    assert run.extraction == truth
    assert (run.input_tokens, run.output_tokens, run.model) == (1200, 300, "gpt-test")
    fmt = completions.kwargs["response_format"]
    assert fmt["type"] == "json_schema" and fmt["json_schema"]["strict"] is True
    content = completions.kwargs["messages"][0]["content"]
    assert content[0]["type"] == "text" and content[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_openai_extractor_invalid_answer() -> None:
    client, _ = fake_client(json.dumps({"result": "SUCCESS"}))
    run = OpenAICompatibleExtractor(client, "m").extract(png())
    assert run.extraction.result is ExtractionResult.NOT_PARSABLE
    assert run.error and "ValidationError" in run.error


def test_openai_extractor_api_error() -> None:
    client, _ = fake_client(TimeoutError("slow"))
    run = OpenAICompatibleExtractor(client, "m").extract(png())
    assert run.extraction.result is ExtractionResult.UNKNOWN_ERROR
    assert run.error == "TimeoutError: slow"


def test_strict_schema_shape() -> None:
    schema = response_schema()
    text = json.dumps(schema)
    assert "$ref" not in text and "$defs" not in text
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])
    item = schema["properties"]["items"]["items"]
    assert item["additionalProperties"] is False and "category" in item["required"]


def test_strip_fences() -> None:
    assert _strip_fences('```json\n{"a":1}\n```') == '{"a":1}'
    assert _strip_fences('{"a":1}') == '{"a":1}'


def test_document_images_and_pdf() -> None:
    pages = png().page_images()
    assert len(pages) == 1
    with Image.open(io.BytesIO(pages[0])) as img:
        assert max(img.size) <= 2048
    pdf_sample = next(s for s in build_samples() if s.file_name.endswith(".pdf"))
    doc = Document.from_upload(render(pdf_sample), pdf_sample.file_name)
    assert doc.is_pdf and len(doc.page_images()) == 1


def test_document_validation() -> None:
    with pytest.raises(UnsupportedDocumentError):
        Document.from_upload(b"x", "a.gif")
    assert Document.from_upload(b"x", "a.jpg", "image/jpg").content_type == "image/jpeg"


def test_fixture_extractor_reads_png_and_pdf_ground_truth() -> None:
    for sample in build_samples():
        run = FixtureExtractor().extract(Document.from_upload(render(sample), sample.file_name))
        assert run.extraction == sample.extraction, sample.file_name
    run = FixtureExtractor().extract(png())
    assert run.extraction.result is ExtractionResult.NOT_PARSABLE
    assert run.extraction.receipt_type is ReceiptType.OTHER
