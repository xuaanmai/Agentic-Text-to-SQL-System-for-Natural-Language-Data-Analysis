"""Unit tests for SQL AST validation (`validate_sql`)."""

from __future__ import annotations

import pytest

from ask2insight.state import ColumnInfo, SchemaContext, TableInfo
from ask2insight.tools.sql_validate import validate_sql


@pytest.fixture
def sample_schema() -> SchemaContext:
    return SchemaContext(
        dataset_id="ds_test",
        tables=[
            TableInfo(
                name="sales",
                columns=[
                    ColumnInfo(name="order_id", dtype="BIGINT"),
                    ColumnInfo(name="city", dtype="VARCHAR"),
                    ColumnInfo(name="amount", dtype="DOUBLE"),
                ],
                row_count=12,
                ddl="CREATE TABLE sales (order_id BIGINT, city VARCHAR, amount DOUBLE);",
            )
        ],
    )


@pytest.mark.parametrize(
    "forbidden_sql",
    [
        "DROP TABLE sales",
        "DELETE FROM sales WHERE order_id = 1",
        "INSERT INTO sales VALUES (13, 'HN', 100)",
        "UPDATE sales SET amount = 0",
        "ATTACH 'other.duckdb' AS other_db",
        "COPY sales TO 'out.csv'",
        "PRAGMA show_tables",
        "SELECT * FROM read_csv_auto('secret.csv')",
        "SELECT 1 FROM sales; DROP TABLE x",
    ],
)
def test_validate_sql_blocks_forbidden_statements(
    sample_schema: SchemaContext,
    forbidden_sql: str,
) -> None:
    res = validate_sql(forbidden_sql, sample_schema)
    assert not res.ok
    assert res.error is not None


def test_validate_sql_blocks_unknown_table(sample_schema: SchemaContext) -> None:
    res = validate_sql("SELECT * FROM nonexistent_table", sample_schema)
    assert not res.ok
    assert res.error is not None
    assert res.error.code == "UNKNOWN_TABLE"


def test_validate_sql_allows_with_cte(sample_schema: SchemaContext) -> None:
    sql = "WITH agg AS (SELECT city, SUM(amount) AS total FROM sales GROUP BY city) SELECT * FROM agg"
    res = validate_sql(sql, sample_schema, max_result_rows=500)
    assert res.ok
    assert "WITH agg AS" in res.data
    assert "LIMIT 500" in res.data


def test_validate_sql_adds_limit_automatically(sample_schema: SchemaContext) -> None:
    res = validate_sql("SELECT order_id, amount FROM sales", sample_schema, max_result_rows=100)
    assert res.ok
    assert "LIMIT 100" in res.data


def test_validate_sql_handles_unclosed_string_token_error(sample_schema: SchemaContext) -> None:
    res = validate_sql("SELECT * FROM sales WHERE city = 'unclosed", sample_schema)
    assert not res.ok
    assert res.error is not None
    assert res.error.code == "SQL_PARSE_ERROR"
