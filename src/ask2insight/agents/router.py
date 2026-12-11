"""Stage 0 Query Router agent classifying user questions into execution routes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ask2insight.budget import BudgetController
from ask2insight.exceptions import Ask2InsightError
from ask2insight.llm.base import LLMClient, LLMMessage
from ask2insight.prompts.loader import load_prompt, render_prompt
from ask2insight.state import AgentState, RouteDecision, SchemaContext
from ask2insight.tools.schema import get_schema


def _format_conversation_history(history: list[dict[str, Any]], max_turns: int = 6) -> str:
    if not history:
        return "Không có lịch sử hội thoại trước đó."

    lines: list[str] = []
    for turn in history[-max_turns:]:
        role = str(turn.get("role", "user"))
        content = str(turn.get("content", "")).strip()
        if content:
            lines.append(f"- {role}: {content}")
    return "\n".join(lines) if lines else "Không có lịch sử hội thoại trước đó."


def _summarize_schema_ctx(schema_ctx: SchemaContext) -> str:
    if not schema_ctx.tables:
        return "Dataset hiện chưa có bảng dữ liệu nào."
    lines: list[str] = []
    for tbl in schema_ctx.tables:
        cols = ", ".join(f"{c.name} ({c.dtype})" for c in tbl.columns[:25])
        if len(tbl.columns) > 25:
            cols += f", ... (+{len(tbl.columns) - 25} cột)"
        lines.append(f"- {tbl.name} ({tbl.row_count} dòng): {cols}")
    return "\n".join(lines)


def _format_schema_summary(state: AgentState) -> str:
    if state.schema_ctx is not None:
        return _summarize_schema_ctx(state.schema_ctx)

    if state.db_path and Path(state.db_path).exists():
        try:
            light_schema = get_schema(state.db_path, dataset_id=state.dataset_id)
            return _summarize_schema_ctx(light_schema)
        except Ask2InsightError:
            pass

    return "Chưa nạp chi tiết schema bảng dữ liệu."


def _was_previous_turn_clarify(state: AgentState) -> bool:
    """Return True if the immediately preceding turn was already a `clarify` prompt."""
    if "(Làm rõ:" in state.question:
        return True
    if not state.conversation_history:
        return False
    last_turn = state.conversation_history[-1]
    return str(last_turn.get("route", "")).strip() == "clarify"


def run_router(
    state: AgentState,
    llm: LLMClient,
    budget: BudgetController,
) -> AgentState:
    """Classify `state.question` into one of the 5 routes and update `state.route_decision`."""
    meta, _ = load_prompt("router")
    prompt = render_prompt(
        "router",
        question=state.question,
        conversation_history=_format_conversation_history(state.conversation_history),
        schema_summary=_format_schema_summary(state),
    )

    messages: list[LLMMessage] = []
    if system_prompt := meta.get("system_prompt"):
        messages.append(LLMMessage(role="system", content=str(system_prompt)))
    messages.append(LLMMessage(role="user", content=prompt))

    try:
        decision, response = llm.complete_json(
            messages=messages,
            response_model=RouteDecision,
            max_retries=1,
        )
        budget.record_llm_call(
            prompt_tokens=response.prompt_tokens,
            completion_tokens=response.completion_tokens,
        )
        if decision.route == "clarify":
            if _was_previous_turn_clarify(state):
                decision = RouteDecision(
                    route="analysis",
                    complexity=max(1, decision.complexity),
                    clarify_question=None,
                    reason="auto_resolve_consecutive_clarify",
                )
            elif not (decision.clarify_question and decision.clarify_question.strip()):
                decision.clarify_question = (
                    "Bạn có thể làm rõ thêm chỉ số hoặc điều kiện cụ thể cần phân tích không?"
                )
    except (ValidationError, json.JSONDecodeError, ValueError):
        budget.record_llm_call(prompt_tokens=0, completion_tokens=0)
        decision = RouteDecision(
            route="analysis",
            complexity=2,
            reason="json_parse_fallback",
        )

    state.route_decision = decision
    return state
