"""SQL AST validation and safety guardrails using sqlglot."""

from __future__ import annotations

import re
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError

from ask2insight.state import SchemaContext
from ask2insight.tools.base import BaseTool, ToolResult

FORBIDDEN_EXPRESSIONS = (
    exp.Drop,
    exp.Delete,
    exp.Insert,
    exp.Update,
    exp.Alter,
    exp.Create,
    exp.Command,
    exp.Copy,
    exp.Pragma,
    exp.Transaction,
    exp.Attach,
    exp.Detach,
)

FORBIDDEN_FUNCTIONS = frozenset(
    {
        "read_csv",
        "read_csv_auto",
        "read_parquet",
        "read_json",
        "read_json_auto",
        "glob",
        "read_text",
        "read_blob",
    }
)


def validate_sql(
    sql: str,
    schema_ctx: SchemaContext,
    max_result_rows: int = 10000,
) -> ToolResult:
    """Validate a DuckDB SQL query via AST inspection and enforce a row LIMIT."""
    if not sql or not sql.strip():
        return ToolResult.fail(
            code="EMPTY_SQL",
            message="Câu truy vấn SQL không được để trống.",
            suggested_fix="Hãy sinh một câu truy vấn SELECT hợp lệ.",
        )

    try:
        statements = sqlglot.parse(sql, read="duckdb")
    except (ParseError, TokenError) as exc:
        clean_err = re.sub(r"\x1b\[[0-9;]*m", "", str(exc))
        return ToolResult.fail(
            code="SQL_PARSE_ERROR",
            message=f"Lỗi cú pháp SQL: {clean_err}",
            suggested_fix="Kiểm tra lại cú pháp DuckDB SQL.",
        )

    if len(statements) != 1 or statements[0] is None:
        return ToolResult.fail(
            code="INVALID_STATEMENT_COUNT",
            message="Chỉ cho phép đúng 1 câu lệnh SQL trong mỗi lần thực thi.",
            suggested_fix="Loại bỏ các câu lệnh thừa hoặc dấu chấm phẩy ngăn cách nhiều lệnh.",
        )

    ast = statements[0]
    if not isinstance(ast, (exp.Select, exp.Union)):
        return ToolResult.fail(
            code="FORBIDDEN_ROOT_STATEMENT",
            message=f"Chỉ cho phép truy vấn SELECT/UNION, không cho phép {type(ast).__name__}.",
            suggested_fix="Viết lại thành câu truy vấn SELECT hoặc WITH ... SELECT.",
        )

    for node in ast.walk():
        if isinstance(node, FORBIDDEN_EXPRESSIONS):
            return ToolResult.fail(
                code="FORBIDDEN_SQL_OPERATION",
                message=f"Phát hiện câu lệnh bị cấm: {type(node).__name__}.",
                suggested_fix="Chỉ được phép truy vấn đọc dữ liệu (SELECT).",
            )
        if isinstance(node, (exp.Anonymous, exp.Func)):
            func_name = (getattr(node, "name", None) or node.sql_name() or "").lower()
            if func_name in FORBIDDEN_FUNCTIONS:
                return ToolResult.fail(
                    code="FORBIDDEN_SQL_FUNCTION",
                    message=f"Hàm '{func_name}' bị cấm vì lý do bảo mật.",
                    suggested_fix="Chỉ truy vấn trực tiếp từ các bảng đã nạp trong dataset.",
                )

    cte_names = {
        c.alias_or_name.lower()
        for c in ast.find_all(exp.CTE)
        if c.alias_or_name
    }
    valid_tables = schema_ctx.table_names()
    valid_lower = {t.lower() for t in valid_tables}

    for table_node in ast.find_all(exp.Table):
        table_name = table_node.name
        if not table_name:
            continue
        t_lower = table_name.lower()
        if t_lower not in cte_names and t_lower not in valid_lower:
            return ToolResult.fail(
                code="UNKNOWN_TABLE",
                message=f"Bảng '{table_name}' không tồn tại trong schema.",
                suggested_fix=f"Các bảng hợp lệ: {valid_tables}",
            )

    if ast.args.get("limit") is None:
        ast = ast.limit(max_result_rows)

    return ToolResult.success(data=ast.sql(dialect="duckdb"))


class ValidateSQLTool(BaseTool):
    """Tool wrapper around `validate_sql`."""

    name = "validate_sql"
    description = "Kiểm tra an toàn AST của câu SQL DuckDB và tự động gắn LIMIT."

    def run(
        self,
        sql: str,
        schema_ctx: SchemaContext,
        max_result_rows: int = 10000,
        **_: Any,
    ) -> ToolResult:
        """Validate SQL against schema_ctx and return ToolResult."""
        return validate_sql(
            sql=sql,
            schema_ctx=schema_ctx,
            max_result_rows=max_result_rows,
        )
