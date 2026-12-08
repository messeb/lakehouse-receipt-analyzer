"""Receipt Analyzer: a receipt validation data product for DuckDB and Databricks."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("receipt-analyzer")
except PackageNotFoundError:  # pragma: no cover - running from a source tree without install
    __version__ = "0.0.0"

__all__ = ["__version__"]
