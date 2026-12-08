"""SQL engines. All take Databricks SQL with `:name` parameters.

* `DuckDBEngine`: local file; transpiles with sqlglot; opens a short-lived connection per
  call so the Streamlit app, the API, the worker and the dispatcher (separate processes) can
  share one DuckDB file (DuckDB allows one writing process at a time; we retry on lock).
* `DatabricksSqlEngine`: a SQL warehouse via databricks-sql-connector (Databricks App, laptop).
* `SparkEngine`: `spark.sql` inside Databricks notebooks and jobs.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from ..sql_compat import prepare_duckdb, to_duckdb

if TYPE_CHECKING:
    import duckdb

Row = dict[str, Any]


class SqlEngine(Protocol):
    name: str

    def execute(self, sql: str, params: dict[str, Any] | None = None) -> int:
        """Run a statement; return the number of affected rows if the engine reports it, else -1."""
        ...

    def query(self, sql: str, params: dict[str, Any] | None = None) -> list[Row]: ...

    def table_exists(self, table: str) -> bool: ...


class DuckDBEngine:
    name = "duckdb"

    def __init__(self, path: str | Path, *, lock_retries: int = 50, lock_wait_s: float = 0.1) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._memory_con: duckdb.DuckDBPyConnection | None = None
        self.lock_retries = lock_retries
        self.lock_wait_s = lock_wait_s

    @contextmanager
    def connection(self) -> Iterator[duckdb.DuckDBPyConnection]:
        import duckdb

        with self._lock:
            if self.path == ":memory:":
                if self._memory_con is None:
                    self._memory_con = duckdb.connect(":memory:")
                    prepare_duckdb(self._memory_con)
                yield self._memory_con
                return
            for attempt in range(self.lock_retries):
                try:
                    con = duckdb.connect(self.path)
                    break
                except duckdb.IOException as exc:  # another process holds the file lock
                    if "lock" not in str(exc).lower() or attempt == self.lock_retries - 1:
                        raise
                    time.sleep(self.lock_wait_s * (1 + attempt % 5))
            try:
                prepare_duckdb(con)
                yield con
            finally:
                con.close()

    def execute(self, sql: str, params: dict[str, Any] | None = None) -> int:
        with self.connection() as con:
            cur = con.execute(to_duckdb(sql), params or {})
            try:
                rows = cur.fetchall()
            except Exception:  # DDL has no result set
                return -1
            if len(rows) == 1 and len(rows[0]) == 1 and isinstance(rows[0][0], int):
                return int(rows[0][0])
            return -1

    def query(self, sql: str, params: dict[str, Any] | None = None) -> list[Row]:
        with self.connection() as con:
            cur = con.execute(to_duckdb(sql), params or {})
            cols = [d[0] for d in cur.description or []]
            return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]

    def execute_native(self, sql: str) -> None:
        """Run DuckDB SQL without transpiling (used for COPY ... TO parquet)."""
        with self.connection() as con:
            con.execute(sql)

    def table_exists(self, table: str) -> bool:
        rows = self.query("SELECT count(*) AS n FROM information_schema.tables WHERE table_name = :t", {"t": table})
        return bool(rows and rows[0]["n"])


class DatabricksSqlEngine:
    """SQL warehouse via databricks-sql-connector; auth through the Databricks SDK config."""

    name = "databricks-sql"

    def __init__(self, warehouse_id: str, catalog: str, schema: str) -> None:
        from databricks import sql
        from databricks.sdk.core import Config

        cfg = Config()
        self.catalog, self.schema = catalog, schema
        self._connect = lambda: sql.connect(
            server_hostname=cfg.host,
            http_path=f"/sql/1.0/warehouses/{warehouse_id}",
            credentials_provider=lambda: cfg.authenticate,
            catalog=catalog,
            schema=schema,
        )

    def _run(self, sql: str, params: dict[str, Any] | None) -> tuple[list[str], list[tuple[Any, ...]]]:
        with self._connect() as con, con.cursor() as cur:
            cur.execute(sql, parameters=params or None)
            if cur.description is None:
                return [], []
            return [d[0] for d in cur.description], [tuple(r) for r in cur.fetchall()]

    def execute(self, sql: str, params: dict[str, Any] | None = None) -> int:
        cols, rows = self._run(sql, params)
        if "num_affected_rows" in cols and rows:
            return int(rows[0][cols.index("num_affected_rows")])
        return -1

    def query(self, sql: str, params: dict[str, Any] | None = None) -> list[Row]:
        cols, rows = self._run(sql, params)
        return [dict(zip(cols, r, strict=True)) for r in rows]

    def table_exists(self, table: str) -> bool:
        rows = self.query(
            "SELECT count(*) AS n FROM information_schema.tables "
            "WHERE table_catalog = :c AND table_schema = :s AND table_name = :t",
            {"c": self.catalog, "s": self.schema, "t": table},
        )
        return bool(rows and rows[0]["n"])


class SparkEngine:
    """`spark.sql` with named parameters. Use inside Databricks notebooks and jobs.

    `inline_params=True` renders the parameters as escaped SQL literals instead of passing
    `args=`: open-source Spark with the Delta extension (the local test setup) does not bind
    named parameters. Databricks Runtime does, so the default stays native binding.
    """

    name = "spark"

    def __init__(self, spark: Any, catalog: str, schema: str, *, inline_params: bool = False) -> None:
        self.spark = spark
        self.catalog, self.schema = catalog, schema
        self.inline_params = inline_params
        spark.catalog.setCurrentCatalog(catalog)  # the API works on Databricks and open-source Spark
        if inline_params:  # local Spark: no bundle created the schema
            spark.sql(f"CREATE SCHEMA IF NOT EXISTS `{schema}`")
        spark.catalog.setCurrentDatabase(schema)

    def _sql(self, sql: str, params: dict[str, Any] | None) -> Any:
        if not params:
            return self.spark.sql(sql)
        if self.inline_params:
            return self.spark.sql(inline_parameters(sql, params))
        return self.spark.sql(sql, args=params)

    def execute(self, sql: str, params: dict[str, Any] | None = None) -> int:
        df = self._sql(sql, params)
        if "num_affected_rows" in df.columns:
            row = df.first()
            return int(row["num_affected_rows"]) if row is not None else 0
        return -1

    def query(self, sql: str, params: dict[str, Any] | None = None) -> list[Row]:
        return [r.asDict(recursive=True) for r in self._sql(sql, params).collect()]

    def table_exists(self, table: str) -> bool:
        return bool(self.spark.catalog.tableExists(f"{self.catalog}.{self.schema}.{table}"))


# ------------------------------------------------------------------------- literals


def spark_literal(value: Any) -> str:  # noqa: PLR0911
    """A Spark SQL literal for a parameter value (strings escaped for Spark's backslash rules)."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float | Decimal):
        return f"CAST('{value}' AS {'DOUBLE' if isinstance(value, float) else 'DECIMAL(38, 10)'})"
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return f"TIMESTAMP '{value.isoformat(sep=' ')}'"
    if isinstance(value, date):
        return f"DATE '{value.isoformat()}'"
    text = str(value).replace("\\", "\\\\").replace("'", "\\'")
    return f"'{text}'"


def inline_parameters(sql: str, params: dict[str, Any]) -> str:
    """Replace `:name` markers outside quotes and comments; leaves `::` casts alone."""
    out: list[str] = []
    i, n = 0, len(sql)
    quote: str | None = None
    while i < n:
        ch = sql[i]
        if quote:
            out.append(ch)
            if ch == "\\" and quote != "`" and i + 1 < n:
                out.append(sql[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"`":
            quote = ch
        elif sql.startswith("--", i):
            end = sql.find("\n", i)
            end = n if end == -1 else end
            out.append(sql[i:end])
            i = end
            continue
        elif ch == ":" and i + 1 < n and sql[i + 1] == ":":
            out.append("::")
            i += 2
            continue
        elif ch == ":" and i + 1 < n and (sql[i + 1].isalpha() or sql[i + 1] == "_"):
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            name = sql[i + 1 : j]
            if name not in params:
                raise KeyError(f"missing SQL parameter :{name}")
            out.append(spark_literal(params[name]))
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)
