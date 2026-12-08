"""Schema inspection tool for reading DuckDB table metadata and DDLs."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import duckdb

from ask2insight.exceptions import Ask2InsightError, DatasetNotFoundError
from ask2insight.state import ColumnInfo, SchemaContext, TableInfo
from ask2insight.tools.base import BaseTool, ToolResult


def get_schema(db_path: Path | str, dataset_id: str = "") -> SchemaContext:
    """Inspect a DuckDB database in read-only mode and return a grounded SchemaContext."""
    path = Path(db_path)
    if not path.exists():
        raise DatasetNotFoundError(f"Không tìm thấy database DuckDB: {path}")

    tables: list[TableInfo] = []
    with duckdb.connect(str(path), read_only=True) as con:
        table_names = sorted(str(row[0]) for row in con.execute("SHOW TABLES").fetchall())

        for table_name in table_names:
            desc_rows = con.execute(f'DESCRIBE "{table_name}"').fetchall()
            columns = [
                ColumnInfo(
                    name=str(row[0]),
                    dtype=str(row[1]),
                    nullable=(str(row[2]).upper() == "YES") if len(row) > 2 else True,
                )
                for row in desc_rows
            ]

            count_row = con.execute(f'SELECT COUNT(*) FROM "{table_name}"').fetchone()
            row_count = int(count_row[0]) if count_row else 0

            cols_ddl = ", ".join(f"{col.name} {col.dtype}" for col in columns)
            ddl = f"CREATE TABLE {table_name} ({cols_ddl});"

            tables.append(
                TableInfo(
                    name=table_name,
                    columns=columns,
                    row_count=row_count,
                    ddl=ddl,
                )
            )

    ddl_all = "\n".join(t.ddl for t in tables)
    schema_hash = hashlib.sha256(ddl_all.encode("utf-8")).hexdigest()

    return SchemaContext(
        dataset_id=dataset_id,
        schema_hash=schema_hash,
        tables=tables,
    )


class GetSchemaTool(BaseTool):
    """Tool wrapper around `get_schema` returning a structured ToolResult."""

    name = "get_schema"
    description = "Đọc danh sách bảng, cột, kiểu dữ liệu, số dòng và DDL từ DuckDB (read-only)."

    def run(self, db_path: Path | str, dataset_id: str = "", **_: Any) -> ToolResult:
        """Execute schema inspection and wrap the result in ToolResult."""
        try:
            schema = get_schema(db_path=db_path, dataset_id=dataset_id)
            return ToolResult.success(data=schema)
        except (Ask2InsightError, duckdb.Error) as exc:
            return ToolResult.fail(
                code="SCHEMA_INSPECTION_ERROR",
                message=str(exc),
                suggested_fix="Kiểm tra lại dataset_id và đường dẫn file database.duckdb.",
            )
