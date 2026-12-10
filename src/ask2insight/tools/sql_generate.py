"""SQL generation tool wrapping ArcticClient and the sql_task_builder prompt."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pandas as pd

from ask2insight.guardrails.prompt_safety import wrap_untrusted_data
from ask2insight.models.sql_generation import ArcticClient, SQLCandidate
from ask2insight.prompts.loader import load_prompt, render_prompt
from ask2insight.state import SchemaContext
from ask2insight.tools.base import BaseTool, ToolResult
from ask2insight.tools.sql_exec import execute_sql
from ask2insight.tools.sql_validate import validate_sql


@dataclass
class _ExecutedCandidate:
    sql: str
    probability: float
    elapsed_ms: float
    signature: str
    exec_data: dict[str, Any]


def _normalize_cell(val: Any) -> Any:
    if pd.isna(val):
        return None
    if isinstance(val, float):
        return round(val, 6)
    return str(val)


def _canonical_result_signature(df: pd.DataFrame) -> str:
    """Compute a canonical SHA-256 signature for a DataFrame result set."""
    if df.empty:
        return hashlib.sha256(b"EMPTY").hexdigest()
    rows = [
        [_normalize_cell(cell) for cell in row]
        for row in df.itertuples(index=False, name=None)
    ]
    rows.sort(key=lambda r: ["" if x is None else str(x) for x in r])
    payload = json.dumps(rows, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _compact_top_values(top_values: list[Any], limit: int = 3) -> list[str]:
    items: list[str] = []
    for entry in top_values[:limit]:
        val = entry.get("value") if isinstance(entry, dict) else entry
        s = str(val)
        if len(s) > 40:
            s = s[:37] + "..."
        items.append(s)
    return items


def _format_profiles(
    schema_ctx: SchemaContext,
    question: str = "",
    max_chars: int = 6000,
) -> str:
    if not schema_ctx.profiles:
        return "None"

    q_lower = question.lower()
    # Prioritize columns mentioned in the question so relevant profiles are never truncated
    ordered = sorted(
        schema_ctx.profiles,
        key=lambda p: (0 if p.column.lower() in q_lower else 1, p.table, p.column),
    )

    lines: list[str] = []
    total_chars = 0
    for p in ordered:
        parts = [f"- {p.table}.{p.column}: distinct={p.distinct_count}"]
        if p.null_rate > 0:
            parts.append(f"null={p.null_rate}")
        if p.min_val is not None or p.max_val is not None:
            parts.append(f"range=[{p.min_val}, {p.max_val}]")
        elif p.top_values:
            parts.append(f"top={_compact_top_values(p.top_values, limit=3)}")

        line = ", ".join(parts)
        if total_chars + len(line) + 1 > max_chars:
            lines.append(f"... ({len(ordered) - len(lines)} more columns omitted)")
            break
        lines.append(line)
        total_chars += len(line) + 1

    return "\n".join(lines)


def _build_sql_prompt_and_system(
    question: str,
    schema_ctx: SchemaContext,
    previous_errors: list[str] | None = None,
    previous_sql: str | None = None,
    current_date: str | None = None,
    max_profile_chars: int = 6000,
) -> tuple[str | None, str]:
    ddl = "\n".join(t.ddl for t in schema_ctx.tables) or "None"
    profiles_text = wrap_untrusted_data(
        "column_profiles",
        _format_profiles(schema_ctx, question=question, max_chars=max_profile_chars),
    )
    errors_text = "\n".join(f"- {err}" for err in previous_errors) if previous_errors else "None"
    prev_sql_text = previous_sql or "None"
    date_text = current_date or date.today().isoformat()

    meta, _ = load_prompt("sql_task_builder")
    system_prompt = meta.get("system_prompt")
    prompt = render_prompt(
        "sql_task_builder",
        question=question,
        ddl=ddl,
        profiles=profiles_text,
        previous_errors=errors_text,
        previous_sql=prev_sql_text,
        current_date=date_text,
    )
    return str(system_prompt) if system_prompt else None, prompt


def generate_sql(
    arctic: ArcticClient,
    question: str,
    schema_ctx: SchemaContext,
    previous_errors: list[str] | None = None,
    previous_sql: str | None = None,
    current_date: str | None = None,
) -> ToolResult:
    """Build the SQL task prompt from schema context and generate SQL via ArcticClient."""
    system_prompt, prompt = _build_sql_prompt_and_system(
        question=question,
        schema_ctx=schema_ctx,
        previous_errors=previous_errors,
        previous_sql=previous_sql,
        current_date=current_date,
        max_profile_chars=arctic.config.max_profile_chars,
    )

    try:
        clean_sql, raw_output = arctic.generate(prompt, system_prompt=system_prompt)
        return ToolResult.success(
            data={
                "sql": clean_sql,
                "raw_output": raw_output,
                "prompt": prompt,
            }
        )
    except (httpx.HTTPError, ValueError, RuntimeError, KeyError) as exc:
        return ToolResult.fail(
            code="SQL_GENERATE_ERROR",
            message=f"Lỗi khi sinh SQL từ ArcticClient: {exc}",
            suggested_fix="Kiểm tra kết nối tới Arctic backend (vLLM/HuggingFace) hoặc thử lại.",
        )


def generate_and_select_best_sql(
    arctic: ArcticClient,
    db_path: Path | str,
    question: str,
    schema_ctx: SchemaContext,
    n: int | None = None,
    temperature: float | None = None,
    timeout_s: float = 30.0,
    max_result_rows: int = 10000,
    previous_errors: list[str] | None = None,
    previous_sql: str | None = None,
    current_date: str | None = None,
) -> ToolResult:
    """Generate N SQL candidates, filter invalid/timed-out ones, cluster by output, and vote."""
    num_candidates = arctic.config.num_candidates if n is None else n
    temp = arctic.config.temperature if temperature is None else temperature
    system_prompt, prompt = _build_sql_prompt_and_system(
        question=question,
        schema_ctx=schema_ctx,
        previous_errors=previous_errors,
        previous_sql=previous_sql,
        current_date=current_date,
        max_profile_chars=arctic.config.max_profile_chars,
    )

    try:
        candidates: list[SQLCandidate] = arctic.generate_candidates(
            prompt, n=num_candidates, temperature=temp, system_prompt=system_prompt
        )
    except (httpx.HTTPError, ValueError, RuntimeError, KeyError) as exc:
        return ToolResult.fail(
            code="SQL_GENERATE_ERROR",
            message=f"Lỗi khi sinh {num_candidates} ứng viên SQL từ ArcticClient: {exc}",
            suggested_fix="Kiểm tra kết nối tới Arctic backend hoặc thử lại.",
        )

    valid_runs: list[_ExecutedCandidate] = []
    candidate_errors: list[str] = []

    for cand in candidates:
        val_res = validate_sql(cand.sql, schema_ctx, max_result_rows=max_result_rows)
        if not val_res.ok:
            err_msg = val_res.error.message if val_res.error else "Validation failed"
            candidate_errors.append(f"[validate] {err_msg}")
            continue

        validated_sql = str(val_res.data)
        exec_res = execute_sql(
            db_path=db_path,
            sql=validated_sql,
            timeout_s=timeout_s,
            max_result_rows=max_result_rows,
        )
        if not exec_res.ok:
            err_msg = exec_res.error.message if exec_res.error else "Execution failed"
            candidate_errors.append(f"[exec] {err_msg}")
            continue

        exec_data = dict(exec_res.data)
        sig = _canonical_result_signature(exec_data["df"])
        valid_runs.append(
            _ExecutedCandidate(
                sql=validated_sql,
                probability=cand.probability,
                elapsed_ms=float(exec_data["elapsed_ms"]),
                signature=sig,
                exec_data=exec_data,
            )
        )

    if not valid_runs:
        return ToolResult.fail(
            code="NO_VALID_SQL_CANDIDATES",
            message=(
                f"Cả {len(candidates)} câu SQL sinh ra đều không hợp lệ hoặc thất bại. "
                + "; ".join(candidate_errors[:3])
            ),
            suggested_fix="Kiểm tra lại schema grounding hoặc sửa câu hỏi rõ ràng hơn.",
        )

    clusters: dict[str, list[_ExecutedCandidate]] = {}
    for run in valid_runs:
        clusters.setdefault(run.signature, []).append(run)

    # Winning cluster: most votes; tie-break by highest model generation probability
    winning_cluster = max(
        clusters.values(),
        key=lambda group: (len(group), max(item.probability for item in group)),
    )
    # Within winning cluster: pick fastest execution (tie-break by highest probability)
    winner = min(
        winning_cluster,
        key=lambda item: (item.elapsed_ms, -item.probability),
    )

    return ToolResult.success(
        data={
            "sql": winner.sql,
            "exec_data": winner.exec_data,
            "votes": len(winning_cluster),
            "total_candidates": len(candidates),
            "valid_candidates": len(valid_runs),
            "probability": winner.probability,
            "elapsed_ms": winner.elapsed_ms,
            "errors": candidate_errors,
        }
    )


class GenerateSQLTool(BaseTool):
    """Tool wrapper around `generate_sql`."""

    name = "generate_sql"
    description = "Sinh câu truy vấn DuckDB SQL từ câu hỏi và SchemaContext bằng ArcticClient."

    def run(
        self,
        arctic: ArcticClient,
        question: str,
        schema_ctx: SchemaContext,
        previous_errors: list[str] | None = None,
        **_: Any,
    ) -> ToolResult:
        """Execute SQL generation and return ToolResult."""
        return generate_sql(
            arctic=arctic,
            question=question,
            schema_ctx=schema_ctx,
            previous_errors=previous_errors,
        )
