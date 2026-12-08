from importlib import resources

import duckdb
import pytest

from receipt_analyzer.pipeline import LAYERS, load_sql
from receipt_analyzer.sql_compat import prepare_duckdb, render, split_statements, to_duckdb


def test_from_json_array_is_rewritten() -> None:
    sql = "SELECT pos, item FROM t LATERAL VIEW posexplode(from_json(j, 'ARRAY<STRING>')) x AS pos, item"
    out = to_duckdb(sql)
    assert "SPARK_JSON_ARRAY" in out.upper()
    con = duckdb.connect()
    prepare_duckdb(con)
    con.execute("""CREATE TABLE t AS SELECT '[{"a":1},{"a":2}]' AS j""")
    assert sorted(con.execute(out).fetchall()) == [(0, '{"a":1}'), (1, '{"a":2}')]


def test_named_parameters() -> None:
    assert "$id" in to_duckdb("SELECT * FROM t WHERE id = :id")


def test_render_and_split() -> None:
    assert render("SELECT {{X}}", {"X": "1"}) == "SELECT 1"
    assert len(split_statements("SELECT 1; SELECT ';'")) == 2


def test_ddl_files_transpile() -> None:
    ddl = resources.files("receipt_analyzer").joinpath("sql/ddl")
    files = sorted(f for f in ddl.iterdir() if f.name.endswith(".sql"))
    assert len(files) >= 7
    con = duckdb.connect()
    for f in files:
        con.execute(to_duckdb(f.read_text()))


@pytest.mark.parametrize(("layer", "table"), [(layer, t) for layer, ts in LAYERS.items() for t in ts])
def test_layer_sql_files_parse(layer: str, table: str) -> None:
    sql = load_sql(layer, table)
    assert sql.lstrip().startswith("--"), "every table SQL starts with a comment (used as table comment)"
    to_duckdb(sql)


def test_spark_inline_parameters_escapes_and_skips_quotes() -> None:
    from datetime import UTC, date, datetime

    from receipt_analyzer.storage.engines import inline_parameters, spark_literal

    sql = "SELECT ':id' AS a, x::int, :id, -- :ignored\n :ts, :d, :s, :n, :f, :b FROM t"
    params = {
        "id": 3,
        "ts": datetime(2026, 12, 8, 10, 0, tzinfo=UTC),
        "d": date(2026, 12, 8),
        "s": "it's \\ fine",
        "n": None,
        "f": 1.5,
        "b": True,
    }
    out = inline_parameters(sql, params)
    assert out.startswith("SELECT ':id' AS a, x::int, 3, -- :ignored\n")
    assert "TIMESTAMP '2026-12-08 10:00:00'" in out and "DATE '2026-12-08'" in out
    assert "'it\\'s \\\\ fine'" in out
    assert "NULL" in out and "CAST('1.5' AS DOUBLE)" in out and out.endswith("TRUE FROM t")
    assert spark_literal("a'b") == "'a\\'b'"
    with pytest.raises(KeyError):
        inline_parameters("SELECT :missing", {})
