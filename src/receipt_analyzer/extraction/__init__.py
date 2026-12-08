"""Receipt extractors: turn an uploaded document into a `ReceiptExtraction`."""

from .base import Document, Extractor, build_extractor
from .fixture import FixtureExtractor
from .openai_compatible import OpenAICompatibleExtractor

__all__ = ["Document", "Extractor", "FixtureExtractor", "OpenAICompatibleExtractor", "build_extractor"]
