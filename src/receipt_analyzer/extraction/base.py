"""Document handling and the extractor protocol."""

from __future__ import annotations

import io
import mimetypes
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from PIL import Image, ImageOps

from ..models import ExtractionRun

if TYPE_CHECKING:
    from ..settings import Settings

SUPPORTED_TYPES = {"image/png", "image/jpeg", "image/webp", "application/pdf"}
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_IMAGE_SIDE = 2048


class UnsupportedDocumentError(ValueError):
    pass


@dataclass(frozen=True)
class Document:
    content: bytes
    filename: str
    content_type: str

    @classmethod
    def from_upload(cls, content: bytes, filename: str, content_type: str | None = None) -> Document:
        ctype = (content_type or mimetypes.guess_type(filename)[0] or "").lower()
        if ctype == "image/jpg":
            ctype = "image/jpeg"
        if ctype not in SUPPORTED_TYPES:
            raise UnsupportedDocumentError(f"unsupported file type {ctype or 'unknown'} ({filename})")
        if not content:
            raise UnsupportedDocumentError("empty file")
        if len(content) > MAX_UPLOAD_BYTES:
            raise UnsupportedDocumentError(f"file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
        return cls(content=content, filename=filename, content_type=ctype)

    @property
    def is_pdf(self) -> bool:
        return self.content_type == "application/pdf"

    def page_images(self, max_pages: int = 3, dpi: int = 150) -> list[bytes]:
        """PNG bytes per page: PDFs are rendered, images are EXIF-rotated, converted and downscaled."""
        if self.is_pdf:
            import pymupdf

            with pymupdf.open(stream=self.content, filetype="pdf") as pdf:
                return [pdf[i].get_pixmap(dpi=dpi).tobytes("png") for i in range(min(max_pages, pdf.page_count))]
        with Image.open(io.BytesIO(self.content)) as img:
            fixed = ImageOps.exif_transpose(img).convert("RGB")
            fixed.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
            buf = io.BytesIO()
            fixed.save(buf, format="PNG", optimize=True)
            return [buf.getvalue()]


class Extractor(Protocol):
    name: str

    def extract(self, document: Document) -> ExtractionRun: ...


def build_extractor(settings: Settings) -> Extractor:
    from ..settings import ExtractorKind
    from .fixture import FixtureExtractor
    from .openai_compatible import OpenAICompatibleExtractor

    if settings.extractor is ExtractorKind.FIXTURE:
        return FixtureExtractor()
    if settings.extractor is ExtractorKind.OPENAI:
        return OpenAICompatibleExtractor.for_openai(settings)
    return OpenAICompatibleExtractor.for_databricks(settings)
