"""Run Databricks SQL on DuckDB.

Every SQL file in `receipt_analyzer/sql/` and every statement in the repository is written
once, in Databricks SQL. On Databricks it runs as is; locally it is transpiled with sqlglot.
The only construct sqlglot cannot map is `from_json(x, 'ARRAY<STRING>')` (a JSON array as an
array of JSON strings, used with `posexplode`); it is rewritten to a DuckDB macro.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import TYPE_CHECKING

import sqlglot
from sqlglot import exp

if TYPE_CHECKING:
    import duckdb

# Column/table COMMENTs and Delta table properties have no DuckDB equivalent; sqlglot drops
# them with a warning per statement. Dropping them is intended.
logging.getLogger("sqlglot").setLevel(logging.ERROR)

DUCKDB_MACROS = [
    "CREATE OR REPLACE MACRO spark_json_array(j) AS CAST(json_extract(j, '$[*]') AS VARCHAR[])",
]


def render(sql: str, params: dict[str, str] | None = None) -> str:
    """Substitute `{{NAME}}` placeholders (identifiers/config, never user input)."""
    for key, value in (params or {}).items():
        sql = sql.replace("{{" + key + "}}", value)
    return sql


def _rewrite(node: exp.Expression) -> exp.Expression:
    if isinstance(node, exp.FromJson):
        schema = node.args.get("expression")
        if isinstance(schema, exp.Literal) and schema.name.replace(" ", "").upper() == "ARRAY<STRING>":
            return exp.Anonymous(this="spark_json_array", expressions=[node.this])
    return node


@lru_cache(maxsize=512)
def to_duckdb(databricks_sql: str) -> str:
    statements = sqlglot.parse(databricks_sql, read="databricks")
    if len(statements) != 1 or statements[0] is None:
        raise ValueError(f"expected exactly one statement, got {len(statements)}")
    return statements[0].transform(_rewrite).sql(dialect="duckdb")


def split_statements(sql: str) -> list[str]:
    """Split a script on `;` using the sqlglot tokenizer (safe for `;` inside strings)."""
    return [s.sql(dialect="databricks") for s in sqlglot.parse(sql, read="databricks") if s is not None]


def prepare_duckdb(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("SET TimeZone = 'UTC'")
    for macro in DUCKDB_MACROS:
        con.execute(macro)
