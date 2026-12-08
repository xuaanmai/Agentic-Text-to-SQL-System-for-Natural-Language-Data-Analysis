"""Unit tests for Arctic SQL output parser (`extract_sql`)."""

from __future__ import annotations

from ask2insight.models.sql_generation import extract_sql


def test_extract_sql_strips_think_and_reads_sql_fence() -> None:
    raw = (
        "<think>\nLet me analyze the schema and columns.\n"
        "We should sum amount grouped by city.\n</think>\n"
        "<answer>\n```sql\nSELECT city, SUM(amount) AS total FROM sales GROUP BY city;\n```\n</answer>"
    )
    assert extract_sql(raw) == "SELECT city, SUM(amount) AS total FROM sales GROUP BY city"


def test_extract_sql_picks_last_fence() -> None:
    raw = (
        "Initial attempt:\n```sql\nSELECT * FROM wrong_table\n```\n"
        "Corrected query:\n```sql\nSELECT order_id, amount FROM sales LIMIT 10\n```"
    )
    assert extract_sql(raw) == "SELECT order_id, amount FROM sales LIMIT 10"


def test_extract_sql_without_fence_supports_with_cte() -> None:
    raw = (
        "<think>Thinking...</think>\n"
        "Final SQL:\n"
        "WITH top_cities AS (SELECT city, SUM(amount) AS rev FROM sales GROUP BY city) "
        "SELECT * FROM top_cities ORDER BY rev DESC;"
    )
    expected = (
        "WITH top_cities AS (SELECT city, SUM(amount) AS rev FROM sales GROUP BY city) "
        "SELECT * FROM top_cities ORDER BY rev DESC"
    )
    assert extract_sql(raw) == expected


def test_extract_sql_strips_trailing_semicolons() -> None:
    raw = "SELECT COUNT(*) FROM sales;;;"
    assert extract_sql(raw) == "SELECT COUNT(*) FROM sales"
