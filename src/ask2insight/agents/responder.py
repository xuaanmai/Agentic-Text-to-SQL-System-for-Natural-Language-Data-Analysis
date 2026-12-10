"""Stage 7 Responder agent packaging all 5 routes into FinalResponse."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from ask2insight.config import AppConfig
from ask2insight.state import AgentState, Evidence, FinalResponse


def _extract_preview_rows(ev: Evidence, max_rows: int = 5) -> list[dict[str, Any]]:
    preview = ev.summary.get("preview_rows") or ev.summary.get("rows") or ev.summary.get("head")
    if isinstance(preview, list):
        return list(preview[:max_rows])

    if ev.parquet_path and Path(ev.parquet_path).exists():
        df = pd.read_parquet(ev.parquet_path).head(max_rows)
        return df.to_dict(orient="records")

    return []


def _rows_to_markdown_table(rows: list[dict[str, Any]], max_rows: int = 10) -> str:
    if not rows:
        return "_Không có dữ liệu trả về._"

    subset = rows[:max_rows]
    columns = list(subset[0].keys())
    header = "| " + " | ".join(str(col) for col in columns) + " |"
    separator = "| " + " | ".join("---" for _ in columns) + " |"
    body_lines = [
        "| " + " | ".join(str(row.get(col, "")) for col in columns) + " |"
        for row in subset
    ]
    return "\n".join([header, separator, *body_lines])


def _append_limitations_section(markdown: str, limitations: list[str]) -> str:
    if not limitations:
        return markdown
    unique_items = list(dict.fromkeys(limitations))
    lim_block = "**Giới hạn:**\n" + "\n".join(f"- {item}" for item in unique_items)
    return f"{markdown}\n\n{lim_block}" if markdown else lim_block


def run_responder(state: AgentState, config: AppConfig | None = None) -> AgentState:
    """Package `AgentState` into `FinalResponse` across all 5 routes."""
    cfg = config or AppConfig()
    preview_limit = cfg.limits.sql_only_preview_rows
    markdown_limit = cfg.limits.markdown_preview_rows
    route = state.route_decision.route if state.route_decision else "sql_only"

    sql_queries: list[dict[str, Any]] = []
    tables_preview: dict[str, list[dict[str, Any]]] = {}
    limitations: list[str] = []

    for ev in state.evidences.values():
        if ev.sql:
            sql_queries.append(
                {
                    "task_id": ev.task_id,
                    "evidence_id": ev.id,
                    "sql": ev.sql,
                }
            )
        tables_preview[ev.id] = _extract_preview_rows(ev, max_rows=preview_limit)

    if state.plan:
        for task in state.plan.tasks:
            if task.status == "failed":
                err_detail = task.errors[-1] if task.errors else "Thực thi thất bại"
                limitations.append(f"Task '{task.id}' thất bại: {err_detail}")

    if state.stop_reason:
        limitations.append(f"Dừng sớm: {state.stop_reason}")

    if state.verifier is not None and not state.verifier.grounding_ok and state.verifier.ungrounded:
        limitations.append(
            f"Một số giá trị chưa đối chiếu được trực tiếp với Evidence: {state.verifier.ungrounded}"
        )

    if route == "clarify":
        clarify_q = (
            state.route_decision.clarify_question
            if state.route_decision and state.route_decision.clarify_question
            else "Bạn có thể làm rõ thêm yêu cầu cần phân tích không?"
        )
        state.final_response = FinalResponse(
            route="clarify",
            answer_markdown=_append_limitations_section(clarify_q, limitations),
            clarify_question=clarify_q,
            limitations=list(dict.fromkeys(limitations)),
        )
        return state

    if route == "out_of_scope":
        reason = (
            state.route_decision.reason
            if state.route_decision and state.route_decision.reason
            else "Yêu cầu nằm ngoài phạm vi phân tích dữ liệu chỉ đọc."
        )
        state.final_response = FinalResponse(
            route="out_of_scope",
            answer_markdown=_append_limitations_section(reason, limitations),
            limitations=list(dict.fromkeys(limitations)),
        )
        return state

    if route == "sql_only":
        md_parts: list[str] = []
        if state.evidences:
            for ev_id, ev in state.evidences.items():
                rows = tables_preview.get(ev_id, [])
                md_parts.append(f"**Kết quả truy vấn (`{ev_id}` — {ev.n_rows} dòng):**")
                if ev.sql:
                    md_parts.append(f"```sql\n{ev.sql}\n```")
                md_parts.append(_rows_to_markdown_table(rows, max_rows=markdown_limit))
        else:
            md_parts.append("Không có kết quả truy vấn nào được thực thi thành công.")
        answer_markdown = "\n\n".join(md_parts)
    elif route == "chart_only":
        if state.charts:
            titles = "\n".join(f"- {c.title or c.chart_id}" for c in state.charts)
            answer_markdown = f"**Đã tạo {len(state.charts)} biểu đồ:**\n{titles}"
        else:
            answer_markdown = "Không tạo được biểu đồ từ dữ liệu hiện có."
    elif state.insight is not None:
        ins = state.insight
        parts = [f"### {ins.headline}"]
        if ins.findings:
            parts.append("\n".join(f"- {f.text}" for f in ins.findings))
        if ins.anomalies:
            parts.append("**Điểm bất thường:**\n" + "\n".join(f"- {a}" for a in ins.anomalies))
        if ins.hypotheses:
            parts.append("**Giả thuyết:**\n" + "\n".join(f"- {h}" for h in ins.hypotheses))
        if ins.recommendations:
            parts.append(
                "**Khuyến nghị:**\n" + "\n".join(f"- {r}" for r in ins.recommendations)
            )
        if ins.limitations:
            limitations.extend(ins.limitations)
        answer_markdown = "\n\n".join(parts)
    else:
        answer_markdown = "Đã hoàn tất xử lý yêu cầu."

    unique_limitations = list(dict.fromkeys(limitations))
    answer_markdown = _append_limitations_section(answer_markdown, unique_limitations)

    state.final_response = FinalResponse(
        route=route,
        answer_markdown=answer_markdown,
        insight=state.insight,
        charts=state.charts,
        sql_queries=sql_queries,
        tables_preview=tables_preview,
        limitations=unique_limitations,
    )
    return state
