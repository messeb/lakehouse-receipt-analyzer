"""Vision-LLM extractor for any OpenAI-compatible chat completions API.

Works unchanged with OpenAI, Azure OpenAI, local servers (Ollama, vLLM) and Databricks
Model Serving / Foundation Model APIs, which expose the same API under
`https://<workspace>/serving-endpoints`. The answer is constrained with a strict JSON schema
(structured outputs) generated from `ReceiptExtraction`, then validated with pydantic.
"""

from __future__ import annotations

import base64
import json
import time
from functools import cache
from importlib import resources
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from ..models import ExtractionResult, ExtractionRun, ReceiptExtraction
from .base import Document

if TYPE_CHECKING:
    from openai import OpenAI

    from ..settings import Settings

PROMPT_VERSION = "2026-12-08"


@cache
def load_prompt() -> str:
    return resources.files("receipt_analyzer.extraction").joinpath("prompt.md").read_text(encoding="utf-8")


def _strictify(schema: dict[str, Any]) -> dict[str, Any]:
    """Make a pydantic JSON schema acceptable for strict structured outputs on every provider.

    * every object gets `additionalProperties: false` and lists all properties in `required`
    * `$ref` is inlined (some providers reject `$ref` with sibling keys such as `description`)
    * keywords that not all providers support (`default`, `format`, `title`, `minimum`,
      `maximum`) are dropped; pydantic still enforces them when the answer is validated
    """
    defs: dict[str, Any] = schema.get("$defs", {})
    dropped = {"default", "format", "title", "minimum", "maximum", "$defs"}

    def visit(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                target = defs[node["$ref"].rsplit("/", 1)[-1]]
                node = {**target, **{k: v for k, v in node.items() if k != "$ref"}}
            node = {k: visit(v) for k, v in node.items() if k not in dropped}
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            return node
        if isinstance(node, list):
            return [visit(v) for v in node]
        return node

    result: dict[str, Any] = visit(schema)
    return result


@cache
def response_schema() -> dict[str, Any]:
    return _strictify(ReceiptExtraction.model_json_schema())


class OpenAICompatibleExtractor:
    def __init__(
        self,
        client: OpenAI,
        model: str,
        *,
        name: str = "openai",
        max_pages: int = 3,
        temperature: float | None = 0.0,
    ) -> None:
        self.client = client
        self.model = model
        self.name = name
        self.max_pages = max_pages
        self.temperature = temperature

    # ---------------------------------------------------------------- factories

    @classmethod
    def for_openai(cls, settings: Settings) -> OpenAICompatibleExtractor:
        from openai import OpenAI

        api_key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else None
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not set (or use RA_EXTRACTOR=fixture for offline mode)")
        client = OpenAI(api_key=api_key, base_url=settings.openai_base_url, timeout=settings.llm_timeout_seconds)
        return cls(client, settings.model, name="openai", max_pages=settings.max_pages)

    @classmethod
    def for_databricks(cls, settings: Settings) -> OpenAICompatibleExtractor:
        """Databricks Model Serving. Auth comes from the Databricks SDK (PAT, OAuth, App service principal)."""
        from databricks.sdk import WorkspaceClient

        client = WorkspaceClient().serving_endpoints.get_open_ai_client()
        client = client.with_options(timeout=settings.llm_timeout_seconds)
        return cls(client, settings.serving_endpoint, name="databricks", max_pages=settings.max_pages)

    # ---------------------------------------------------------------- extraction

    def _messages(self, document: Document) -> list[dict[str, Any]]:
        content: list[dict[str, Any]] = [{"type": "text", "text": load_prompt()}]
        for png in document.page_images(max_pages=self.max_pages):
            data = base64.b64encode(png).decode("ascii")
            content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}})
        return [{"role": "user", "content": content}]

    def extract(self, document: Document) -> ExtractionRun:
        started = time.perf_counter()
        raw: str | None = None
        usage = None
        try:
            kwargs: dict[str, Any] = {}
            if self.temperature is not None:
                kwargs["temperature"] = self.temperature
            kwargs["messages"] = self._messages(document)
            response = self.client.chat.completions.create(
                model=self.model,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "receipt_extraction", "strict": True, "schema": response_schema()},
                },
                **kwargs,
            )
            usage = response.usage
            raw = response.choices[0].message.content or ""
            extraction = ReceiptExtraction.model_validate(json.loads(_strip_fences(raw)))
            error = None
        except (json.JSONDecodeError, ValidationError) as exc:
            extraction = ReceiptExtraction.empty(ExtractionResult.NOT_PARSABLE, notes="model answer was not valid")
            error = f"{type(exc).__name__}: {exc}"[:2000]
        except Exception as exc:  # network, auth, rate limits: recorded, the receipt goes to manual review
            extraction = ReceiptExtraction.empty(ExtractionResult.UNKNOWN_ERROR, notes="extractor failed")
            error = f"{type(exc).__name__}: {exc}"[:2000]
        return ExtractionRun(
            extraction=extraction,
            extractor=self.name,
            model=self.model,
            prompt_version=PROMPT_VERSION,
            raw_response=raw,
            input_tokens=getattr(usage, "prompt_tokens", None),
            output_tokens=getattr(usage, "completion_tokens", None),
            latency_ms=int((time.perf_counter() - started) * 1000),
            error=error,
        )


def _strip_fences(text: str) -> str:
    """Some models wrap JSON in ``` fences despite structured outputs."""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    return text.strip()
