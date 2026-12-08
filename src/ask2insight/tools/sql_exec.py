"""Read-only DuckDB SQL execution tool with timeout interruption and row truncation."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import duckdb

from ask2insight.tools.base import BaseTool, ToolResult


def execute_sql(
    db_path: Path | str,
    sql: str,
    timeout_s: float = 30.0,
    max_result_rows: int = 10000,
) -> ToolResult:
    """Execute a SQL query against DuckDB in read-only mode with timeout protection."""
    path = Path(db_path)
    if not path.exists():
        return ToolResult.fail(
            code="DATASET_NOT_FOUND",
            message=f"Không tìm thấy database DuckDB: {path}",
            suggested_fix="Kiểm tra lại dataset_id và đường dẫn database.",
        )

    con = duckdb.connect(str(path), read_only=True)
    timed_out = threading.Event()

    def _on_timeout() -> None:
        timed_out.set()
        con.interrupt()

    timer = threading.Timer(timeout_s, _on_timeout)
    timer.start()

    try:
        t0 = time.perf_counter()
        rel = con.execute(sql)
        df = rel.fetchdf()
        elapsed_ms = (time.perf_counter() - t0) * 1000

        truncated = False
        if len(df) > max_result_rows:
            df = df.iloc[:max_result_rows]
            truncated = True

        return ToolResult.success(
            data={
                "df": df,
                "columns": [str(c) for c in df.columns],
                "n_rows": len(df),
                "truncated": truncated,
                "elapsed_ms": elapsed_ms,
                "rows": df.to_dict(orient="records"),
            }
        )
    except duckdb.InterruptException:
        if timed_out.is_set():
            return ToolResult.fail(
                code="SQL_TIMEOUT",
                message=f"Truy vấn vượt quá {timeout_s}s",
                suggested_fix="Thêm điều kiện lọc WHERE hoặc giảm độ phức tạp JOIN/GROUP BY",
            )
        return ToolResult.fail(
            code="SQL_INTERRUPTED",
            message="Truy vấn bị ngắt trong quá trình thực thi.",
        )
    except duckdb.Error as exc:
        return ToolResult.fail(
            code="SQL_EXECUTION_ERROR",
            message=str(exc),
            suggested_fix="Kiểm tra lại tên bảng, tên cột và cú pháp DuckDB SQL.",
        )
    finally:
        timer.cancel()
        con.close()


class ExecuteSQLTool(BaseTool):
    """Tool wrapper around `execute_sql`."""

    name = "execute_sql"
    description = "Thực thi câu SQL trên DuckDB ở chế độ read-only có giới hạn thời gian và số dòng."

    def run(
        self,
        db_path: Path | str,
        sql: str,
        timeout_s: float = 30.0,
        max_result_rows: int = 10000,
        **_: Any,
    ) -> ToolResult:
        """Execute SQL and return ToolResult."""
        return execute_sql(
            db_path=db_path,
            sql=sql,
            timeout_s=timeout_s,
            max_result_rows=max_result_rows,
        )
