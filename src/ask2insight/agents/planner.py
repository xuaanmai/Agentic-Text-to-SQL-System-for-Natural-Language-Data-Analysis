"""Stage 2 Planner agent building and replanning DAG execution plans."""

from __future__ import annotations

import json
import re

from pydantic import ValidationError, model_validator

from ask2insight.budget import BudgetController
from ask2insight.guardrails.prompt_safety import wrap_untrusted_data
from ask2insight.llm.base import LLMClient, LLMMessage
from ask2insight.prompts.loader import load_prompt, render_prompt
from ask2insight.state import AgentState, Plan, Task
from ask2insight.tools.sql_generate import _format_profiles

_MAX_TASKS = 8


def _extract_max_task_number(tasks: list[Task]) -> int:
    max_num = 0
    for task in tasks:
        match = re.match(r"^t(\d+)$", task.id.strip(), flags=re.IGNORECASE)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return max(max_num, len(tasks))


def _build_replan_context(
    existing_tasks: list[Task],
    replan_reason: str | None,
    missing_questions: list[str] | None,
) -> str:
    done_tasks = [t for t in existing_tasks if t.status == "done"]
    failed_tasks = [t for t in existing_tasks if t.status == "failed"]

    if not done_tasks and not failed_tasks and not replan_reason and not missing_questions:
        return "Không có (lập kế hoạch lần đầu)."

    parts: list[str] = []
    if replan_reason:
        parts.append(f"- Lý do replan: {replan_reason}")
    if missing_questions:
        mq_lines = "\n".join(f"  * {q}" for q in missing_questions)
        parts.append(f"- Các câu hỏi/khía cạnh còn thiếu cần bổ sung:\n{mq_lines}")
    if done_tasks:
        done_lines = "\n".join(
            f"  * {t.id} (done): {t.question}" for t in done_tasks
        )
        parts.append(
            f"- Các task ĐÃ HOÀN THÀNH (giữ nguyên, không tạo lại):\n{done_lines}"
        )
    if failed_tasks:
        fail_lines = "\n".join(
            f"  * {t.id} (failed): {t.question} — Lỗi: {t.errors[-1] if t.errors else 'N/A'}"
            for t in failed_tasks
        )
        parts.append(f"- Các task THẤT BẠI trước đó (cần đổi hướng tiếp cận):\n{fail_lines}")

    next_idx = _extract_max_task_number(existing_tasks) + 1
    parts.append(f"- Hãy đặt ID cho các task mới bắt đầu từ `t{next_idx}`.")
    return "\n".join(parts)


def _make_replan_response_model(done_tasks: list[Task]) -> type[Plan]:
    """Create a Plan subclass whose DAG validator permits `depends_on` pointing to `done_tasks`."""
    if not done_tasks:
        return Plan

    done_map = {t.id: t for t in done_tasks}

    class _ReplanDraft(Plan):
        @model_validator(mode="after")
        def validate_dag(self) -> _ReplanDraft:
            if len(self.tasks) > _MAX_TASKS:
                raise ValueError("Số lượng task không được vượt quá 8")

            task_map: dict[str, Task] = {}
            for task in self.tasks:
                if task.id in task_map:
                    raise ValueError(f"Phát hiện task id trùng lặp: '{task.id}'")
                task_map[task.id] = task

            combined_map: dict[str, Task] = {**done_map, **task_map}
            for task in self.tasks:
                for dep in task.depends_on:
                    if dep not in combined_map:
                        raise ValueError(
                            f"Task '{task.id}' phụ thuộc vào task không tồn tại: '{dep}'"
                        )

            state_color: dict[str, int] = {tid: 0 for tid in combined_map}

            def dfs(node_id: str) -> None:
                state_color[node_id] = 1
                for dep in combined_map[node_id].depends_on:
                    if state_color.get(dep) == 1:
                        raise ValueError("Phát hiện phụ thuộc vòng giữa các task")
                    if state_color.get(dep, 2) == 0:
                        dfs(dep)
                state_color[node_id] = 2

            for tid in combined_map:
                if state_color[tid] == 0:
                    dfs(tid)

            return self

    return _ReplanDraft


def _merge_replan_tasks(
    existing_tasks: list[Task],
    done_tasks: list[Task],
    draft_tasks: list[Task],
) -> list[Task]:
    done_by_id = {t.id: t for t in done_tasks}
    used_ids = {t.id for t in existing_tasks} | set(done_by_id.keys())
    next_num = _extract_max_task_number(existing_tasks) + 1

    raw_new_tasks: list[Task] = []
    for task in draft_tasks:
        existing_done = done_by_id.get(task.id)
        if existing_done is not None and (
            task.status == "done"
            or task.question.strip().lower() == existing_done.question.strip().lower()
        ):
            continue
        raw_new_tasks.append(task)

    remaining_slots = max(0, _MAX_TASKS - len(done_tasks))
    raw_new_tasks = raw_new_tasks[:remaining_slots]

    id_remap: dict[str, str] = {}
    for task in raw_new_tasks:
        if task.id in used_ids:
            while f"t{next_num}" in used_ids:
                next_num += 1
            new_id = f"t{next_num}"
            next_num += 1
        else:
            new_id = task.id
        id_remap[task.id] = new_id
        used_ids.add(new_id)

    remapped_new: list[Task] = []
    for task in raw_new_tasks:
        new_deps = [id_remap.get(dep, dep) for dep in task.depends_on]
        remapped_new.append(
            task.model_copy(
                update={
                    "id": id_remap[task.id],
                    "depends_on": new_deps,
                    "status": "pending",
                }
            )
        )

    return [*done_tasks, *remapped_new]


def run_planner(
    state: AgentState,
    llm: LLMClient,
    budget: BudgetController,
    replan_reason: str | None = None,
    missing_questions: list[str] | None = None,
) -> AgentState:
    """Generate or update `state.plan` (preserving `done` tasks during replanning)."""
    existing_tasks = list(state.tasks)
    done_tasks = [t for t in existing_tasks if t.status == "done"]
    is_replan = bool(done_tasks or replan_reason or missing_questions)

    complexity = state.route_decision.complexity if state.route_decision else 2
    ddl = (
        "\n".join(t.ddl for t in state.schema_ctx.tables)
        if state.schema_ctx and state.schema_ctx.tables
        else "Chưa có thông tin DDL."
    )
    profiles = (
        wrap_untrusted_data(
            "column_profiles",
            _format_profiles(state.schema_ctx, question=state.question),
        )
        if state.schema_ctx
        else "None"
    )
    replan_context = _build_replan_context(
        existing_tasks=existing_tasks,
        replan_reason=replan_reason,
        missing_questions=missing_questions,
    )

    meta, _ = load_prompt("planner")
    prompt = render_prompt(
        "planner",
        question=state.question,
        complexity=complexity,
        ddl=ddl,
        profiles=profiles,
        replan_context=replan_context,
    )

    messages: list[LLMMessage] = []
    if system_prompt := meta.get("system_prompt"):
        messages.append(LLMMessage(role="system", content=str(system_prompt)))
    messages.append(LLMMessage(role="user", content=prompt))

    response_model = _make_replan_response_model(done_tasks) if is_replan else Plan

    try:
        draft_plan, response = llm.complete_json(
            messages=messages,
            response_model=response_model,
            max_retries=2,
        )
        budget.record_llm_call(
            prompt_tokens=response.prompt_tokens,
            completion_tokens=response.completion_tokens,
        )
        if is_replan:
            merged_tasks = _merge_replan_tasks(
                existing_tasks=existing_tasks,
                done_tasks=done_tasks,
                draft_tasks=draft_plan.tasks,
            )
            final_plan = Plan(
                goal=draft_plan.goal,
                tasks=merged_tasks,
                success_criteria=(
                    draft_plan.success_criteria
                    or (state.plan.success_criteria if state.plan else [])
                ),
                needs_insight=draft_plan.needs_insight,
            )
        else:
            final_plan = Plan(
                goal=draft_plan.goal,
                tasks=draft_plan.tasks,
                success_criteria=draft_plan.success_criteria,
                needs_insight=draft_plan.needs_insight,
            )
    except (ValidationError, json.JSONDecodeError, ValueError):
        budget.record_llm_call(prompt_tokens=0, completion_tokens=0)
        next_num = _extract_max_task_number(existing_tasks) + 1
        fallback_questions = missing_questions or [state.question]
        remaining_slots = max(0, _MAX_TASKS - len(done_tasks))
        fallback_new = [
            Task(
                id=f"t{next_num + idx}",
                type="sql",
                question=q,
            )
            for idx, q in enumerate(fallback_questions[:remaining_slots])
        ]
        if not is_replan:
            fallback_tasks = [Task(id="t1", type="sql", question=state.question)]
        else:
            fallback_tasks = [*done_tasks, *fallback_new]
        final_plan = Plan(
            goal=state.plan.goal if state.plan else state.question,
            tasks=fallback_tasks,
            success_criteria=(
                state.plan.success_criteria if state.plan else [state.question]
            ),
            needs_insight=(
                state.route_decision.route == "analysis"
                if state.route_decision
                else True
            ),
        )

    state.plan = final_plan
    return state
