"""Workflow orchestrator graph for Ask2Insight (Stage 0 -> Stage 3 + sql_only)."""

from __future__ import annotations

import hashlib

from ask2insight.agents.planner import run_planner
from ask2insight.agents.responder import run_responder
from ask2insight.agents.router import run_router
from ask2insight.agents.schema_grounding import run_schema_grounding
from ask2insight.agents.task_executor import run_task_executor
from ask2insight.budget import BudgetController
from ask2insight.config import AppConfig
from ask2insight.llm.base import LLMClient
from ask2insight.models.sql_generation import ArcticClient
from ask2insight.state import AgentState, Evidence, RouteDecision
from ask2insight.tools.ask_user import ask_user
from ask2insight.tools.base import ToolError
from ask2insight.tools.sql_exec import execute_sql
from ask2insight.tools.sql_generate import generate_sql
from ask2insight.tools.sql_validate import validate_sql


def _format_tool_error(error: ToolError | None, fallback: str) -> str:
    if error is None:
        return fallback
    if error.suggested_fix:
        return f"{error.message} (Gợi ý: {error.suggested_fix})"
    return error.message


class Ask2InsightGraph:
    """Main orchestrator wiring Router, Schema Grounding, Planner, Executor, and Responder."""

    def __init__(
        self,
        config: AppConfig | None = None,
        llm_client: LLMClient | None = None,
        arctic_client: ArcticClient | None = None,
    ) -> None:
        self.config = config or AppConfig()
        self.llm_client = llm_client
        self.arctic_client = arctic_client or ArcticClient(self.config.arctic)

    def run(self, state: AgentState) -> AgentState:
        """Execute Stage 0 -> Stage 1 -> Stage 2 -> Stage 3 state machine."""
        budget = BudgetController(limits=self.config.limits, state=state.budget)

        # Stage 0: Router
        if state.route_decision is None:
            if self.llm_client is not None:
                state = run_router(state, self.llm_client, budget)
            else:
                state.route_decision = RouteDecision(
                    route="analysis",
                    complexity=2,
                    reason="no_llm_client_fallback",
                )

        route = state.route_decision.route

        if route == "clarify":
            clarify_q = (
                state.route_decision.clarify_question
                or "Bạn có thể làm rõ thêm yêu cầu cần phân tích không?"
            )
            ask_user(clarify_q, state=state)
            return state

        if route == "out_of_scope":
            return run_responder(state, self.config)

        if route == "sql_only":
            return self.run_sql_only(state)

        if route == "chart_only" and state.evidences:
            return run_responder(state, self.config)

        # Stage 1: Schema Grounding
        if state.schema_ctx is None:
            state = run_schema_grounding(state, self.config)

        # Stage 2 -> Stage 3: Planner <-> Task Executor with bounded replans
        replan_reason: str | None = None
        while True:
            if stop_reason := budget.check():
                state.stop_reason = stop_reason
                return run_responder(state, self.config)

            if self.llm_client is not None:
                state = run_planner(
                    state,
                    self.llm_client,
                    budget,
                    replan_reason=replan_reason,
                )
            elif state.plan is None:
                return run_responder(state, self.config)

            if stop_reason := budget.check():
                state.stop_reason = stop_reason
                return run_responder(state, self.config)

            state, needs_replan = run_task_executor(
                state=state,
                llm=self.llm_client,
                arctic=self.arctic_client,
                budget=budget,
                config=self.config,
            )

            if needs_replan and budget.state.replans < self.config.limits.max_replans:
                budget.record_replan()
                replan_reason = "Task executor yêu cầu lập lại kế hoạch."
                continue
            break

        # Materialize temporary DataFrames into Evidence summaries until Stage 4 Consolidator
        preview_limit = self.config.limits.sql_only_preview_rows
        for task in state.tasks:
            if task.status == "done" and task.id in state._raw_results:
                df = state._raw_results[task.id]
                ev_id = task.evidence_id or f"ev_{task.id}"
                task.evidence_id = ev_id
                if ev_id not in state.evidences:
                    state.evidences[ev_id] = Evidence(
                        id=ev_id,
                        task_id=task.id,
                        sql=task.sql,
                        n_rows=len(df),
                        columns=[str(c) for c in df.columns],
                        summary={
                            "preview_rows": df.head(preview_limit).to_dict(orient="records"),
                            "attempts": task.attempts,
                        },
                    )

        return run_responder(state, self.config)

    def run_sql_only(self, state: AgentState) -> AgentState:
        """Execute the `sql_only` pipeline with bounded self-repair retries."""
        if state.route_decision is None:
            state.route_decision = RouteDecision(
                route="sql_only",
                complexity=1,
                reason="run_sql_only",
            )

        if state.schema_ctx is None:
            state = run_schema_grounding(state, self.config)
        assert state.schema_ctx is not None

        max_attempts = max(1, self.config.limits.max_sql_attempts_per_task)
        preview_limit = self.config.limits.sql_only_preview_rows
        previous_sql: str | None = None
        previous_errors: list[str] = []
        seen_sql_hashes: set[str] = set()

        for attempt in range(max_attempts):
            gen_res = generate_sql(
                arctic=self.arctic_client,
                question=state.question,
                schema_ctx=state.schema_ctx,
                previous_errors=previous_errors or None,
                previous_sql=previous_sql,
            )
            if not gen_res.ok:
                state.stop_reason = _format_tool_error(
                    gen_res.error, "Không thể sinh câu SQL."
                )
                break

            raw_sql = str(gen_res.data["sql"])
            sql_hash = hashlib.sha256(raw_sql.strip().encode("utf-8")).hexdigest()
            if sql_hash in seen_sql_hashes:
                last_err = previous_errors[-1] if previous_errors else raw_sql
                state.stop_reason = f"Mô hình lặp lại câu SQL đã lỗi trước đó: {last_err}"
                break
            seen_sql_hashes.add(sql_hash)

            val_res = validate_sql(
                sql=raw_sql,
                schema_ctx=state.schema_ctx,
                max_result_rows=preview_limit,
            )
            if not val_res.ok:
                err_msg = _format_tool_error(val_res.error, "Câu SQL không hợp lệ.")
                previous_sql = raw_sql
                previous_errors.append(err_msg)
                state.stop_reason = err_msg
                continue

            validated_sql = str(val_res.data)
            exec_res = execute_sql(
                db_path=state.db_path,
                sql=validated_sql,
                timeout_s=float(self.config.limits.query_timeout_seconds),
                max_result_rows=preview_limit,
            )
            if not exec_res.ok:
                err_msg = _format_tool_error(exec_res.error, "Thực thi SQL thất bại.")
                previous_sql = validated_sql
                previous_errors.append(err_msg)
                state.stop_reason = err_msg
                continue

            state.stop_reason = None
            exec_data = exec_res.data
            evidence = Evidence(
                id="ev_sql_1",
                task_id="sql_only",
                sql=validated_sql,
                n_rows=int(exec_data["n_rows"]),
                columns=list(exec_data["columns"]),
                summary={
                    "preview_rows": exec_data["rows"],
                    "truncated": exec_data["truncated"],
                    "elapsed_ms": exec_data["elapsed_ms"],
                    "attempts": attempt + 1,
                },
            )
            state.evidences[evidence.id] = evidence
            return run_responder(state, self.config)

        return run_responder(state, self.config)
