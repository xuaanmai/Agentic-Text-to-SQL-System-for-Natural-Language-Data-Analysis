"""Stage 3b Result Evaluator combining fast deterministic rules and optional Light LLM."""

from __future__ import annotations

import json
import re
from typing import Literal

import pandas as pd
import sqlglot
from pydantic import BaseModel, Field, ValidationError
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError

from ask2insight.budget import BudgetController
from ask2insight.guardrails.prompt_safety import wrap_untrusted_data
from ask2insight.llm.base import LLMClient, LLMMessage
from ask2insight.prompts.loader import render_prompt
from ask2insight.state import SchemaContext, Task
from ask2insight.tools.base import ToolError, ToolResult

EvalAction = Literal[
    "accept",
    "repair_sql",
    "re_ground",
    "re_prompt",
    "replan",
    "give_up_task",
]


class EvaluationDecision(BaseModel):
    """Structured decision returned by ResultEvaluator."""

    action: EvalAction
    reason: str = ""
    target_columns: list[str] = Field(default_factory=list)
    missing_columns: list[str] = Field(default_factory=list)
    suggested_fix: str | None = None


class _LLMEvalOutput(BaseModel):
    action: EvalAction
    reason: str = ""


def _error_kind(err: ToolError | str) -> str:
    text = f"{err.code}: {err.message}" if isinstance(err, ToolError) else str(err)
    duck_match = re.search(
        r"\b(Binder Error|Catalog Error|Parser Error|Conversion Error|Runtime Error)\b",
        text,
        flags=re.IGNORECASE,
    )
    if duck_match:
        return duck_match.group(1).lower()
    if isinstance(err, ToolError):
        return err.code.lower()
    code_match = re.match(r"^\[?([A-Z0-9_]+)\]?", text.strip())
    if code_match:
        return code_match.group(1).lower()
    return text.strip().splitlines()[0][:60].lower()


def _extract_where_string_literals(sql: str) -> list[tuple[str, str]]:
    """Extract `(column_name, string_literal)` pairs from equality/LIKE filters in WHERE."""
    try:
        ast = sqlglot.parse_one(sql, read="duckdb")
    except (ParseError, TokenError):
        return []

    where = ast.args.get("where")
    if where is None:
        return []

    pairs: list[tuple[str, str]] = []
    for node in where.walk():
        if isinstance(node, (exp.EQ, exp.ILike, exp.Like)):
            left, right = node.left, node.right
            if isinstance(left, exp.Column) and isinstance(right, exp.Literal) and right.is_string:
                pairs.append((left.name, str(right.this)))
            elif isinstance(right, exp.Column) and isinstance(left, exp.Literal) and left.is_string:
                pairs.append((right.name, str(left.this)))
    return pairs


def _find_unmatched_literal_columns(sql: str, schema_ctx: SchemaContext) -> list[str]:
    pairs = _extract_where_string_literals(sql)
    if not pairs:
        return []

    profiles_by_col: dict[str, list[str]] = {}
    for prof in schema_ctx.profiles:
        vals: list[str] = []
        for item in prof.top_values:
            raw_val = item.get("value") if isinstance(item, dict) else item
            if raw_val is not None:
                vals.append(str(raw_val).strip().lower())
        profiles_by_col[prof.column.lower()] = vals

    mismatched: list[str] = []
    for col_name, literal in pairs:
        col_key = col_name.lower()
        lit_norm = literal.strip().strip("%").lower()
        known_vals = profiles_by_col.get(col_key)
        if (
            (known_vals is None or (known_vals and lit_norm not in known_vals))
            and col_name not in mismatched
        ):
            mismatched.append(col_name)
    return mismatched


class ResultEvaluator:
    """Two-tier evaluator (deterministic rules + optional Light LLM) for SQL task results."""

    def __init__(
        self,
        llm: LLMClient | None = None,
        budget: BudgetController | None = None,
    ) -> None:
        self.llm = llm
        self.budget = budget

    def evaluate(
        self,
        task: Task,
        exec_result: ToolResult,
        schema_ctx: SchemaContext,
        sql: str = "",
        route: str = "analysis",
        complexity: int = 2,
    ) -> EvaluationDecision:
        """Evaluate SQL execution result via Layer 1 rules and optional Layer 2 Light LLM."""
        # Tier 1, Rule 1: Execution or validation error
        if not exec_result.ok or exec_result.error is not None:
            err = exec_result.error or ToolError(code="SQL_ERROR", message="Lỗi thực thi SQL.")
            curr_kind = _error_kind(err)
            prev_kind = _error_kind(task.errors[-1]) if task.errors else None
            if prev_kind is not None and curr_kind == prev_kind:
                return EvaluationDecision(
                    action="re_ground",
                    reason=f"Lỗi lặp lại loại '{curr_kind}': {err.message}",
                    suggested_fix=err.suggested_fix,
                )
            return EvaluationDecision(
                action="repair_sql",
                reason=err.message,
                suggested_fix=err.suggested_fix,
            )

        data = exec_result.data if isinstance(exec_result.data, dict) else {}
        df: pd.DataFrame = data.get("df", pd.DataFrame())

        # Tier 1, Rule 2: Empty DataFrame with ungrounded string filter literal
        if df.empty:
            target_cols = _find_unmatched_literal_columns(sql or task.sql or "", schema_ctx)
            if target_cols:
                return EvaluationDecision(
                    action="re_ground",
                    reason=(
                        f"Kết quả 0 dòng; giá trị lọc ở cột {target_cols} "
                        "không khớp với profile hiện có."
                    ),
                    target_columns=target_cols,
                    suggested_fix=f"Profile lại các cột {target_cols} để lấy giá trị chính xác.",
                )

        # Tier 1, Rule 3: Missing expected_columns (case-insensitive)
        if task.expected_columns:
            actual_lower = {str(col).lower() for col in df.columns}
            missing = [col for col in task.expected_columns if col.lower() not in actual_lower]
            if missing:
                schema_cols_lower = {
                    col.name.lower()
                    for tbl in schema_ctx.tables
                    for col in tbl.columns
                }
                missing_schema_cols = [c for c in missing if c.lower() in schema_cols_lower]
                # Only force SQL repair if the query returned fewer columns than expected
                # or actually omitted a real schema column; allow reasonable aggregate aliases
                # (e.g. `student_count` instead of `count`).
                if len(df.columns) < len(task.expected_columns) or missing_schema_cols:
                    return EvaluationDecision(
                        action="repair_sql",
                        reason=f"Kết quả thiếu các cột kỳ vọng: {missing}",
                        missing_columns=missing,
                        suggested_fix=f"Đảm bảo SELECT trả về đủ các cột: {missing}",
                    )

        # Tier 2: Light LLM only for analysis route with complexity >= 2
        if self.llm is not None and route == "analysis" and complexity >= 2:
            return self._evaluate_with_llm(task=task, df=df, sql=sql or task.sql or "")

        return EvaluationDecision(
            action="accept",
            reason="Đạt toàn bộ kiểm tra quy tắc tầng 1.",
        )

    def _evaluate_with_llm(self, task: Task, df: pd.DataFrame, sql: str) -> EvaluationDecision:
        assert self.llm is not None
        preview_rows = df.head(10).to_dict(orient="records") if not df.empty else []
        summary_text = wrap_untrusted_data(
            "sql_result_preview",
            json.dumps(preview_rows, ensure_ascii=False, default=str),
        )
        prompt = render_prompt(
            "result_evaluator",
            task_question=task.question,
            sql=sql,
            n_rows=len(df),
            columns=[str(c) for c in df.columns],
            result_summary=summary_text,
        )
        try:
            decision, resp = self.llm.complete_json(
                messages=[LLMMessage(role="user", content=prompt)],
                response_model=_LLMEvalOutput,
                max_retries=1,
            )
            if self.budget is not None:
                self.budget.record_llm_call(resp.prompt_tokens, resp.completion_tokens)
            return EvaluationDecision(action=decision.action, reason=decision.reason)
        except (ValidationError, json.JSONDecodeError, ValueError):
            if self.budget is not None:
                self.budget.record_llm_call(0, 0)
            return EvaluationDecision(
                action="accept",
                reason="eval_llm_fallback",
            )
