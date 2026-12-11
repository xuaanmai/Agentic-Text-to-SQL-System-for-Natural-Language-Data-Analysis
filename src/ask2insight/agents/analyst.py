"""Stage 5 Analyst agent: Python derived metrics, Plotly charts, and structured Insight."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from ask2insight.budget import BudgetController
from ask2insight.config import AppConfig
from ask2insight.guardrails.prompt_safety import wrap_untrusted_data
from ask2insight.llm.base import LLMClient, LLMMessage
from ask2insight.prompts.loader import render_prompt
from ask2insight.state import AgentState, Insight
from ask2insight.tools.chart import ChartSpec, make_chart
from ask2insight.tools.python_sandbox import run_python


class _PythonCodeOutput(BaseModel):
    code: str = ""
    description: str = ""


class _ChartSpecListOutput(BaseModel):
    charts: list[ChartSpec] = Field(default_factory=list)


def _format_evidences_summary(state: AgentState) -> str:
    if not state.evidences:
        return "Không có Evidence nào."

    payload: dict[str, Any] = {}
    for eid, ev in state.evidences.items():
        payload[eid] = {
            "task_id": ev.task_id,
            "n_rows": ev.n_rows,
            "columns": ev.columns,
            "summary": ev.summary,
        }
    return wrap_untrusted_data(
        "evidences_summary",
        json.dumps(payload, ensure_ascii=False, default=str),
    )


def _get_evidence_paths(state: AgentState) -> dict[str, Path]:
    return {
        eid: Path(ev.parquet_path)
        for eid, ev in state.evidences.items()
        if ev.parquet_path and Path(ev.parquet_path).exists()
    }


def _generate_and_run_python(
    llm: LLMClient,
    budget: BudgetController,
    base_prompt: str,
    evidence_paths: dict[str, Path],
    timeout_s: int,
    max_retries: int = 1,
) -> tuple[bool, Any, str | None]:
    """Ask LLM for Python code, run in sandbox, and retry up to `max_retries` on error."""
    messages = [LLMMessage(role="user", content=base_prompt)]

    for attempt in range(max_retries + 1):
        if budget.check() is not None:
            return False, None, "Hết ngân sách thực thi."

        try:
            code_out, resp = llm.complete_json(
                messages=messages,
                response_model=_PythonCodeOutput,
                max_retries=1,
            )
            budget.record_llm_call(resp.prompt_tokens, resp.completion_tokens)
        except (ValidationError, json.JSONDecodeError, ValueError) as exc:
            budget.record_llm_call(0, 0)
            return False, None, f"Lỗi sinh JSON mã Python: {exc}"

        code = code_out.code.strip()
        if not code:
            return True, None, None

        exec_res = run_python(
            code=code,
            evidence_paths=evidence_paths,
            timeout_s=timeout_s,
        )
        if exec_res.ok:
            return True, exec_res.data, None

        err_msg = exec_res.error.message if exec_res.error else "Lỗi thực thi Python sandbox."
        if attempt >= max_retries:
            return False, None, err_msg

        messages.append(LLMMessage(role="assistant", content=code_out.model_dump_json()))
        messages.append(
            LLMMessage(
                role="user",
                content=(
                    f"Mã Python vừa chạy bị lỗi: {err_msg}. "
                    "Hãy sửa lại mã Python hợp lệ (chỉ dùng pandas/numpy/scipy/math, "
                    "gán kết quả vào biến `result`) và trả về JSON."
                ),
            )
        )

    return False, None, "Không thể thực thi mã Python."


_CHART_INTENT_KEYWORDS = ("biểu đồ", "chart", "plot", "graph", "vẽ", "trực quan")


def _wants_chart(question: str) -> bool:
    q = question.lower()
    return any(kw in q for kw in _CHART_INTENT_KEYWORDS)


def _generate_charts(
    state: AgentState,
    llm: LLMClient,
    budget: BudgetController,
    force_chart: bool = False,
) -> AgentState:
    """Ask LLM for 1-2 ChartSpec definitions and render them via `make_chart`."""
    if not state.evidences or budget.check() is not None:
        return state

    ev_catalog = [
        {
            "evidence_id": eid,
            "n_rows": ev.n_rows,
            "columns": ev.columns,
            "sample": ev.summary.get("head", [])[:3],
        }
        for eid, ev in state.evidences.items()
        if ev.parquet_path and Path(ev.parquet_path).exists()
    ]
    if not ev_catalog:
        return state

    if force_chart:
        guidance = (
            "QUAN TRỌNG: Chỉ đề xuất biểu đồ nếu có bảng Evidence thực sự chứa đúng các cột và phép "
            "tổng hợp mà câu hỏi yêu cầu (ví dụ nếu cần đếm/tổng hợp theo nhóm mà Evidence hiện có chỉ "
            "là vài dòng dữ liệu mẫu thô chưa gom nhóm, hãy trả về {\"charts\": []} để hệ thống chạy "
            "truy vấn SQL mới).\n"
        )
    else:
        guidance = (
            "QUAN TRỌNG: Chỉ đề xuất biểu đồ khi thực sự hữu ích và trực quan (có dữ liệu đã gom nhóm/"
            "so sánh từ 2 điểm dữ liệu trở lên). Nếu câu hỏi chỉ là khám phá cấu trúc/lĩnh vực dữ liệu, "
            "trả về 1 con số duy nhất, hoặc bảng Evidence chỉ là vài dòng mẫu thô chưa tổng hợp thì "
            "hãy trả về {\"charts\": []}.\n"
        )

    prompt = (
        "Bạn là chuyên gia trực quan hóa dữ liệu. Dựa trên câu hỏi của người dùng và "
        "các bảng Evidence bên dưới, hãy quyết định có nên vẽ biểu đồ Plotly hay không (tối đa 2 biểu đồ).\n\n"
        f"Câu hỏi: {state.question}\n\n"
        f"Danh sách Evidence:\n{json.dumps(ev_catalog, ensure_ascii=False, default=str)}\n\n"
        "Các loại `chart_type` hợp lệ: bar (hỗ trợ barmode='group'|'stack', orientation='v'|'h', "
        "y có thể là 1 cột hoặc list cột), line, area, scatter (hỗ trợ size), pie (hỗ trợ hole, top_n), "
        "box, histogram, heatmap (hỗ trợ z), combo (2 trục Y với y và y2).\n"
        f"{guidance}"
        "Chỉ trả về JSON hợp lệ theo dạng:\n"
        '{"charts": [{"chart_type": "bar", "evidence_id": "e1", "x": "...", "y": "...", '
        '"title": "...", "x_label": "...", "y_label": "..."}]}'
    )

    try:
        spec_list, resp = llm.complete_json(
            messages=[LLMMessage(role="user", content=prompt)],
            response_model=_ChartSpecListOutput,
            max_retries=1,
        )
        budget.record_llm_call(resp.prompt_tokens, resp.completion_tokens)
    except (ValidationError, json.JSONDecodeError, ValueError):
        budget.record_llm_call(0, 0)
        return state

    for spec in spec_list.charts[:2]:
        ev = state.evidences.get(spec.evidence_id)
        if ev is None:
            continue
        chart_res = make_chart(spec=spec, evidence=ev)
        if chart_res.ok and chart_res.data is not None:
            state.charts.append(chart_res.data)

    return state


def run_chart_only(
    state: AgentState,
    llm: LLMClient,
    budget: BudgetController,
) -> AgentState:
    """Generate charts directly from existing session `state.evidence` (Step 3 only)."""
    return _generate_charts(state=state, llm=llm, budget=budget, force_chart=True)


def run_analyst(
    state: AgentState,
    llm: LLMClient,
    budget: BudgetController,
    config: AppConfig | None = None,
) -> AgentState:
    """Execute Stage 5 Analyst: Python tasks, derived metrics, Plotly charts, and Insight."""
    cfg = config or AppConfig()
    timeout_s = cfg.guardrails.python_timeout_seconds
    evidence_paths = _get_evidence_paths(state)
    evidences_summary = _format_evidences_summary(state)

    # Step 1: Execute any pending `type == "python"` tasks from the Plan
    for task in state.tasks:
        if task.type != "python" or task.status != "pending":
            continue
        if budget.check() is not None:
            break

        task.status = "running"
        task_prompt = (
            "Viết đoạn mã Python (chỉ dùng pandas, numpy, scipy, math, statistics) "
            "để hoàn thành task phân tích sau. Dữ liệu đã được nạp sẵn trong dict `dfs` "
            f"với các khóa {list(evidence_paths.keys())}. Gán kết quả vào biến `result`.\n\n"
            f"Task: {task.question}\n"
            f"Cột kỳ vọng: {task.expected_columns}\n"
            f"Tóm tắt Evidence:\n{evidences_summary}\n\n"
            'Trả về JSON: {"code": "...", "description": "..."}'
        )
        ok, data, err = _generate_and_run_python(
            llm=llm,
            budget=budget,
            base_prompt=task_prompt,
            evidence_paths=evidence_paths,
            timeout_s=timeout_s,
            max_retries=1,
        )
        if ok:
            task.status = "done"
            if data is not None:
                state.python_outputs[task.id] = data
        else:
            task.status = "failed"
            if err:
                task.errors.append(err)

    # Step 2: Generate derived metrics via Python sandbox (skip for simple complexity=1 queries)
    complexity = state.route_decision.complexity if state.route_decision else 2
    if complexity >= 2 and evidence_paths and budget.check() is None:
        derived_prompt = (
            "Dựa trên câu hỏi của người dùng và các bảng Evidence đã nạp sẵn trong `dfs` "
            f"(khóa: {list(evidence_paths.keys())}), hãy viết 1 đoạn mã Python ngắn tính các "
            "chỉ số dẫn xuất hữu ích (như tỷ trọng %, tốc độ tăng trưởng, chênh lệch, trung bình) "
            "và gán vào biến `result` (dict). Nếu không cần tính thêm gì, trả `code` là chuỗi rỗng.\n\n"
            f"Câu hỏi: {state.question}\n"
            f"Tóm tắt Evidence:\n{evidences_summary}\n\n"
            'Trả về JSON: {"code": "...", "description": "..."}'
        )
        ok, data, _ = _generate_and_run_python(
            llm=llm,
            budget=budget,
            base_prompt=derived_prompt,
            evidence_paths=evidence_paths,
            timeout_s=timeout_s,
            max_retries=1,
        )
        if ok and data is not None:
            state.python_outputs["derived_metrics"] = data

    # Step 3: Generate 1-2 Plotly charts only when meaningful or explicitly requested
    if complexity >= 2 or _wants_chart(state.question):
        state = _generate_charts(
            state=state,
            llm=llm,
            budget=budget,
            force_chart=_wants_chart(state.question),
        )

    # Step 4: Synthesize structured Insight using `analyst_insight.md`
    if budget.check() is None:
        goal = state.plan.goal if state.plan else state.question
        criteria = (
            "\n".join(f"- {c}" for c in state.plan.success_criteria)
            if state.plan and state.plan.success_criteria
            else f"- Trả lời chính xác câu hỏi: {state.question}"
        )
        failed_lines = [
            f"- {t.id}: {t.question} ({t.errors[-1] if t.errors else 'thất bại'})"
            for t in state.tasks
            if t.status == "failed"
        ]
        failed_text = "\n".join(failed_lines) if failed_lines else "Không có."
        python_text = (
            wrap_untrusted_data(
                "python_outputs",
                json.dumps(state.python_outputs, ensure_ascii=False, default=str),
            )
            if state.python_outputs
            else "Không có."
        )

        insight_prompt = render_prompt(
            "analyst_insight",
            question=state.question,
            goal=goal,
            success_criteria=criteria,
            evidences_summary=evidences_summary,
            python_outputs=python_text,
            failed_tasks=failed_text,
        )
        try:
            insight, resp = llm.complete_json(
                messages=[LLMMessage(role="user", content=insight_prompt)],
                response_model=Insight,
                max_retries=1,
            )
            budget.record_llm_call(resp.prompt_tokens, resp.completion_tokens)
            state.insight = insight
        except (ValidationError, json.JSONDecodeError, ValueError):
            budget.record_llm_call(0, 0)

    return state
