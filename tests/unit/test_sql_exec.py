"""Unit tests for read-only DuckDB SQL execution (`execute_sql`)."""

from __future__ import annotations

from pathlib import Path

from ask2insight.tools.schema import get_schema
from ask2insight.tools.sql_exec import execute_sql


def test_execute_sql_select_succeeds(temp_duckdb_path: Path) -> None:
    schema = get_schema(temp_duckdb_path, dataset_id="ds_test")
    table_name = schema.tables[0].name

    res = execute_sql(
        temp_duckdb_path,
        f'SELECT city, SUM(amount) AS total FROM "{table_name}" GROUP BY city ORDER BY total DESC',
    )
    assert res.ok
    assert res.data["n_rows"] > 0
    assert res.data["columns"] == ["city", "total"]
    assert res.data["truncated"] is False


def test_execute_sql_rejects_write_in_read_only_mode(temp_duckdb_path: Path) -> None:
    schema = get_schema(temp_duckdb_path, dataset_id="ds_test")
    table_name = schema.tables[0].name

    res = execute_sql(temp_duckdb_path, f'DROP TABLE "{table_name}"')
    assert not res.ok
    assert res.error is not None
    assert res.error.code == "SQL_EXECUTION_ERROR"


def test_execute_sql_timeout_returns_sql_timeout(temp_duckdb_path: Path) -> None:
    res = execute_sql(
        temp_duckdb_path,
        "SELECT COUNT(*) FROM range(100000000) a, range(100) b",
        timeout_s=0.1,
    )
    assert not res.ok
    assert res.error is not None
    assert res.error.code == "SQL_TIMEOUT"
