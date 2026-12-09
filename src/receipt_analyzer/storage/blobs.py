"""Where the uploaded files live: a local folder (also `/Volumes/...` FUSE paths in Databricks
notebooks) or a Unity Catalog volume through the Files API (Databricks Apps, laptops)."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Protocol

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def safe_name(filename: str) -> str:
    name = _SAFE.sub("_", Path(filename).name).strip("._") or "receipt"
    return name[-120:]


class BlobStore(Protocol):
    def put(self, receipt_id: str, filename: str, content: bytes) -> str:
        """Store the file and return its URI."""
        ...

    def get(self, uri: str) -> bytes: ...


class LocalBlobStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def put(self, receipt_id: str, filename: str, content: bytes) -> str:
        path = self.root / receipt_id[:2] / f"{receipt_id}__{safe_name(filename)}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path.as_posix()

    def get(self, uri: str) -> bytes:
        return Path(uri).read_bytes()


class VolumeBlobStore:
    """Unity Catalog volume, e.g. `/Volumes/workspace/receipts/landing`."""

    def __init__(self, volume_path: str) -> None:
        from databricks.sdk import WorkspaceClient

        self.volume_path = volume_path.rstrip("/")
        self.client = WorkspaceClient()

    def put(self, receipt_id: str, filename: str, content: bytes) -> str:
        path = f"{self.volume_path}/{receipt_id[:2]}/{receipt_id}__{safe_name(filename)}"
        self.client.files.upload(path, io.BytesIO(content), overwrite=True)
        return path

    def get(self, uri: str) -> bytes:
        response = self.client.files.download(uri)
        if response.contents is None:
            raise FileNotFoundError(uri)
        return response.contents.read()
