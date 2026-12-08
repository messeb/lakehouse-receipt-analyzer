"""Medallion build: bronze (operational tables) → silver → gold.

The same SQL files run on DuckDB (transpiled) and on Databricks (Spark / SQL warehouse).
Tables are rebuilt with `CREATE OR REPLACE TABLE ... AS` on each run; the operational
bronze/ops tables are append-only and never touched here.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from .storage.engines import DuckDBEngine, SqlEngine

# Ordered: a table may only depend on tables listed before it.
LAYERS: dict[str, list[str]] = {
    "silver": ["silver_receipts", "silver_receipt_items", "silver_receipt_decisions", "silver_decision_findings"],
    "gold": [
        "gold_receipts",
        "gold_daily_kpis",
        "gold_policy_kpis",
        "gold_finding_counts",
        "gold_review_queue",
        "gold_category_spend",
    ],
}


@dataclass(frozen=True)
class TableResult:
    table: str
    rows: int
    seconds: float


def load_sql(layer: str, table: str) -> str:
    return resources.files("receipt_analyzer").joinpath(f"sql/{layer}/{table}.sql").read_text(encoding="utf-8")


def table_comment(sql: str) -> str:
    lines = [ln[2:].strip() for ln in sql.splitlines() if ln.startswith("--")]
    return " ".join(lines)


def build_layers(
    engine: SqlEngine, layers: tuple[str, ...] = ("silver", "gold"), export_parquet_dir: str | Path | None = None
) -> list[TableResult]:
    results = []
    for layer in layers:
        for table in LAYERS[layer]:
            started = time.perf_counter()
            sql = load_sql(layer, table)
            engine.execute(f"CREATE OR REPLACE TABLE {table} AS\n{sql}")
            if engine.name != "duckdb":
                comment = table_comment(sql).replace("'", "\\'")
                engine.execute(f"COMMENT ON TABLE {table} IS '{comment}'")
            rows = int(engine.query(f"SELECT count(*) AS n FROM {table}")[0]["n"])
            results.append(TableResult(table, rows, round(time.perf_counter() - started, 3)))
            if export_parquet_dir and isinstance(engine, DuckDBEngine):
                out = Path(export_parquet_dir) / layer / f"{table}.parquet"
                out.parent.mkdir(parents=True, exist_ok=True)
                engine.execute_native(f"COPY {table} TO '{out.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    return results
