"""Column profiling tool for DuckDB schema grounding."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from ask2insight.exceptions import Ask2InsightError, DatasetNotFoundError
from ask2insight.guardrails.pii import mask_pii_value
from ask2insight.state import ColumnProfile, SchemaContext
from ask2insight.tools.base import BaseTool, ToolResult

_NUMERIC_OR_DATE_PREFIXES = (
    "TINYINT",
    "SMALLINT",
    "INT",
    "INTEGER",
    "BIGINT",
    "HUGEINT",
    "UTINYINT",
    "USMALLINT",
    "UINTEGER",
    "UBIGINT",
    "FLOAT",
    "DOUBLE",
    "REAL",
    "DECIMAL",
    "NUMERIC",
    "DATE",
    "TIME",
    "TIMESTAMP",
    "DATETIME",
)


def _is_numeric_or_date(dtype: str) -> bool:
    upper = dtype.upper().strip()
    return any(upper.startswith(prefix) for prefix in _NUMERIC_OR_DATE_PREFIXES)


def _to_json_safe(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def profile_column(
    db_path: Path | str,
    schema: SchemaContext,
    table: str,
    column: str,
    top_n: int = 10,
    pii_patterns: Sequence[str] | None = None,
    enable_pii_masking: bool = True,
) -> ColumnProfile:
    """Compute distinct count, null rate, top-N values, and min/max for a validated column."""
    table_info = next((t for t in schema.tables if t.name == table), None)
    if table_info is None:
        raise DatasetNotFoundError(f"Không tìm thấy bảng '{table}' trong SchemaContext")

    col_info = next((c for c in table_info.columns if c.name == column), None)
    if col_info is None:
        raise DatasetNotFoundError(
            f"Không tìm thấy cột '{column}' trong bảng '{table}'"
        )

    path = Path(db_path)
    if not path.exists():
        raise DatasetNotFoundError(f"Không tìm thấy database DuckDB: {path}")

    with duckdb.connect(str(path), read_only=True) as con:
        stats_row = con.execute(
            f'SELECT COUNT(*), '
            f'SUM(CASE WHEN "{column}" IS NULL THEN 1 ELSE 0 END), '
            f'COUNT(DISTINCT "{column}") '
            f'FROM "{table}"'
        ).fetchone()

        total_rows = int(stats_row[0] or 0) if stats_row else 0
        null_count = int(stats_row[1] or 0) if stats_row else 0
        distinct_count = int(stats_row[2] or 0) if stats_row else 0
        null_rate = round(null_count / total_rows, 4) if total_rows > 0 else 0.0

        top_rows = con.execute(
            f'SELECT "{column}", COUNT(*) AS cnt '
            f'FROM "{table}" '
            f'WHERE "{column}" IS NOT NULL '
            f'GROUP BY 1 ORDER BY 2 DESC LIMIT ?',
            [top_n],
        ).fetchall()
        top_values = [
            {
                "value": mask_pii_value(
                    column,
                    _to_json_safe(r[0]),
                    patterns=pii_patterns,
                    enabled=enable_pii_masking,
                ),
                "count": int(r[1]),
            }
            for r in top_rows
        ]

        min_val: Any = None
        max_val: Any = None
        if _is_numeric_or_date(col_info.dtype) and total_rows > 0:
            mm_row = con.execute(
                f'SELECT MIN("{column}"), MAX("{column}") FROM "{table}"'
            ).fetchone()
            if mm_row:
                min_val = mask_pii_value(
                    column,
                    _to_json_safe(mm_row[0]),
                    patterns=pii_patterns,
                    enabled=enable_pii_masking,
                )
                max_val = mask_pii_value(
                    column,
                    _to_json_safe(mm_row[1]),
                    patterns=pii_patterns,
                    enabled=enable_pii_masking,
                )

    return ColumnProfile(
        table=table,
        column=column,
        distinct_count=distinct_count,
        top_values=top_values,
        null_rate=null_rate,
        min_val=min_val,
        max_val=max_val,
    )


class ProfileColumnTool(BaseTool):
    """Tool wrapper around `profile_column` returning a structured ToolResult."""

    name = "profile_column"
    description = "Thống kê null_rate, distinct_count, top-N giá trị và min/max của một cột."

    def run(
        self,
        db_path: Path | str,
        schema: SchemaContext,
        table: str,
        column: str,
        top_n: int = 10,
        **_: Any,
    ) -> ToolResult:
        """Execute column profiling and wrap the result in ToolResult."""
        try:
            profile = profile_column(
                db_path=db_path,
                schema=schema,
                table=table,
                column=column,
                top_n=top_n,
            )
            return ToolResult.success(data=profile)
        except (Ask2InsightError, duckdb.Error) as exc:
            return ToolResult.fail(
                code="COLUMN_PROFILE_ERROR",
                message=str(exc),
                suggested_fix="Kiểm tra lại tên bảng và tên cột có tồn tại trong SchemaContext.",
            )
