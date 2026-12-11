"""Workflow orchestrator graph for Ask2Insight (Stage 0 -> Stage 7 + Tracing)."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

from ask2insight.agents.analyst import run_analyst, run_chart_only
from ask2insight.agents.consolidator import run_consolidator
from ask2insight.agents.planner import run_planner
from ask2insight.agents.responder import run_responder
from ask2insight.agents.router import run_router
from ask2insight.agents.schema_grounding import run_schema_grounding
from ask2insight.agents.task_executor import run_task_executor
from ask2insight.agents.verifier import run_verifier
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
from ask2insight.tracing import Tracer


def _format_tool_error(error: ToolError | None, fallback: str) -> str:
    if error is None:
        return fallback
    if error.suggested_fix:
        return f"{error.message} (Gợi ý: {error.suggested_fix})"
    return error.message


def _total_tokens(budget: BudgetController) -> int:
    return budget.state.prompt_tokens + budget.state.completion_tokens


class Ask2InsightGraph:
    """Main orchestrator wiring Stage 0 -> Stage 7, outer verification loop, and JSONL tracing."""

    def __init__(
        self,
        config: AppConfig | None = None,
        llm_client: LLMClient | None = None,
        arctic_client: ArcticClient | None = None,
    ) -> None:
        self.config = config or AppConfig()
        self.llm_client = llm_client
        self.arctic_client = arctic_client or ArcticClient(self.config.arctic)

    def run(
        self,
        state: AgentState,
        tracer: Tracer | None = None,
    ) -> AgentState:
        """Execute the full Stage 0 -> Stage 7 state machine with outer-loop verification."""
        budget = BudgetController(limits=self.config.limits, state=state.budget)
        active_tracer = tracer or Tracer(
            session_id=state.session_id or "default",
            traces_dir=Path(self.config.data_dir) / "traces",
        )

        # Stage 0: Router
        t0 = time.perf_counter()
        tok0 = _total_tokens(budget)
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
        active_tracer.log(
            node="router",
            route=route,
            input_summary=state.question[:120],
            output_summary=f"route={route}, complexity={state.route_decision.complexity}",
            decision_reason=state.route_decision.reason,
            tokens=_total_tokens(budget) - tok0,
            latency_ms=(time.perf_counter() - t0) * 1000,
        )

        if route == "clarify":
            t0 = time.perf_counter()
            clarify_q = (
                state.route_decision.clarify_question
                or "Bạn có thể làm rõ thêm yêu cầu cần phân tích không?"
            )
            ask_user(clarify_q, state=state)
            active_tracer.log(
                node="responder",
                route=route,
                output_summary=clarify_q[:120],
                decision_reason="clarify_question",
                latency_ms=(time.perf_counter() - t0) * 1000,
            )
            return state

        if route == "out_of_scope":
            t0 = time.perf_counter()
            state = run_responder(state, self.config)
            active_tracer.log(
                node="responder",
                route=route,
                decision_reason="out_of_scope",
                latency_ms=(time.perf_counter() - t0) * 1000,
            )
            return state

        if route == "sql_only":
            t0 = time.perf_counter()
            state = self.run_sql_only(state)
            active_tracer.log(
                node="sql_only_pipeline",
                route=route,
                output_summary=f"evidences={len(state.evidences)}",
                decision_reason=state.stop_reason or "ok",
                latency_ms=(time.perf_counter() - t0) * 1000,
            )
            return state

        chart_evidences = state.evidences or state.prior_evidences
        if route == "chart_only" and chart_evidences:
            state.evidences = dict(chart_evidences)
            t0 = time.perf_counter()
            tok0 = _total_tokens(budget)
            if self.llm_client is not None:
                state = run_chart_only(state, self.llm_client, budget)
            if state.charts:
                active_tracer.log(
                    node="analyst_chart_only",
                    route=route,
                    output_summary=f"charts={len(state.charts)}",
                    decision_reason="reused_session_evidences",
                    tokens=_total_tokens(budget) - tok0,
                    latency_ms=(time.perf_counter() - t0) * 1000,
                )
                state = run_responder(state, self.config)
                active_tracer.log(node="responder", route=route, decision_reason="chart_only_done")
                return state
            state.evidences = {}
            active_tracer.log(
                node="analyst_chart_only",
                route=route,
                output_summary="charts=0",
                decision_reason="existing_evidences_insufficient_fallback_to_sql",
                tokens=_total_tokens(budget) - tok0,
                latency_ms=(time.perf_counter() - t0) * 1000,
            )

        # Stage 1: Schema Grounding
        t0 = time.perf_counter()
        if state.schema_ctx is None:
            state = run_schema_grounding(state, self.config)
        active_tracer.log(
            node="schema_grounding",
            route=route,
            output_summary=(
                f"tables={len(state.schema_ctx.tables) if state.schema_ctx else 0}, "
                f"profiles={len(state.schema_ctx.profiles) if state.schema_ctx else 0}"
            ),
            latency_ms=(time.perf_counter() - t0) * 1000,
        )

        # Outer loop: Stage 2 (Planner) -> Stage 3 (Task Executor) -> Stage 4 (Consolidator)
        #             -> Stage 5 (Analyst) -> Stage 6 (Verifier)
        replan_reason: str | None = None
        missing_questions: list[str] | None = None
        last_valid_insight = state.insight

        while True:
            # Stage 2 <-> Stage 3 inner replan loop
            while True:
                if stop_reason := budget.check():
                    state.stop_reason = stop_reason
                    if state.insight is None and last_valid_insight is not None:
                        state.insight = last_valid_insight
                    return self._finalize(state, route, active_tracer)

                t0 = time.perf_counter()
                tok0 = _total_tokens(budget)
                if self.llm_client is not None:
                    state = run_planner(
                        state,
                        self.llm_client,
                        budget,
                        replan_reason=replan_reason,
                        missing_questions=missing_questions,
                    )
                elif state.plan is None:
                    return self._finalize(state, route, active_tracer)
                active_tracer.log(
                    node="planner",
                    route=route,
                    attempt=budget.state.replans + budget.state.outer_loops + 1,
                    output_summary=f"tasks={len(state.tasks)}",
                    decision_reason=replan_reason or "initial_plan",
                    tokens=_total_tokens(budget) - tok0,
                    latency_ms=(time.perf_counter() - t0) * 1000,
                )
                replan_reason = None
                missing_questions = None

                if stop_reason := budget.check():
                    state.stop_reason = stop_reason
                    if state.insight is None and last_valid_insight is not None:
                        state.insight = last_valid_insight
                    return self._finalize(state, route, active_tracer)

                t0 = time.perf_counter()
                tok0 = _total_tokens(budget)
                state, needs_replan = run_task_executor(
                    state=state,
                    llm=self.llm_client,
                    arctic=self.arctic_client,
                    budget=budget,
                    config=self.config,
                )
                done_cnt = sum(1 for t in state.tasks if t.status == "done")
                active_tracer.log(
                    node="task_executor",
                    route=route,
                    output_summary=f"done={done_cnt}/{len(state.tasks)}",
                    decision_reason="replan" if needs_replan else "tasks_finished",
                    tokens=_total_tokens(budget) - tok0,
                    latency_ms=(time.perf_counter() - t0) * 1000,
                )

                if needs_replan and budget.state.replans < self.config.limits.max_replans:
                    budget.record_replan()
                    replan_reason = "replan: Task executor yêu cầu lập lại kế hoạch."
                    continue
                break

            # Stage 4: Consolidator
            t0 = time.perf_counter()
            state = run_consolidator(state, self.config)
            active_tracer.log(
                node="consolidator",
                route=route,
                output_summary=f"evidences={len(state.evidences)}",
                latency_ms=(time.perf_counter() - t0) * 1000,
            )

            if not state.evidences:
                if not state.stop_reason:
                    state.stop_reason = "Không có kết quả truy vấn nào thành công để phân tích."
                return self._finalize(state, route, active_tracer)

            # Stage 5: Analyst (or Chart-only)
            if self.llm_client is not None and budget.check() is None:
                t0 = time.perf_counter()
                tok0 = _total_tokens(budget)
                if route == "chart_only":
                    state = run_chart_only(state, self.llm_client, budget)
                    active_tracer.log(
                        node="analyst_chart_only",
                        route=route,
                        output_summary=f"charts={len(state.charts)}",
                        tokens=_total_tokens(budget) - tok0,
                        latency_ms=(time.perf_counter() - t0) * 1000,
                    )
                    break

                state = run_analyst(state, self.llm_client, budget, self.config)
                active_tracer.log(
                    node="analyst",
                    route=route,
                    attempt=budget.state.outer_loops + 1,
                    output_summary=(
                        f"charts={len(state.charts)}, "
                        f"has_insight={state.insight is not None}"
                    ),
                    tokens=_total_tokens(budget) - tok0,
                    latency_ms=(time.perf_counter() - t0) * 1000,
                )
            else:
                break

            # Stage 6: Verifier + Outer Loop
            t0 = time.perf_counter()
            tok0 = _total_tokens(budget)
            state = run_verifier(state, self.llm_client, budget)
            v = state.verifier
            ver_passed = bool(
                v is not None and v.grounding_ok and v.sufficient and v.interpretation_ok
            )
            active_tracer.log(
                node="verifier",
                route=route,
                attempt=budget.state.outer_loops + 1,
                output_summary=(
                    f"grounding_ok={v.grounding_ok if v else False}, "
                    f"sufficient={v.sufficient if v else False}, "
                    f"interpretation_ok={v.interpretation_ok if v else False}"
                ),
                decision_reason="passed" if ver_passed else "outer_loop_retry",
                tokens=_total_tokens(budget) - tok0,
                latency_ms=(time.perf_counter() - t0) * 1000,
            )

            if ver_passed:
                break

            if budget.state.outer_loops >= self.config.limits.max_outer_loops:
                break

            if stop_reason := budget.check():
                state.stop_reason = stop_reason
                break

            budget.record_outer_loop()
            if v and v.missing_questions:
                missing_questions = list(v.missing_questions)
            elif v and v.ungrounded:
                missing_questions = [f"Kiểm chứng lại các số liệu chưa khớp: {v.ungrounded}"]
            else:
                missing_questions = [state.question]
            replan_reason = "outer_loop: Verifier yêu cầu bổ sung hoặc kiểm chứng lại."
            if state.insight is not None:
                last_valid_insight = state.insight
            state.insight = None

        if state.insight is None and last_valid_insight is not None:
            state.insight = last_valid_insight
        return self._finalize(state, route, active_tracer)

    def _finalize(self, state: AgentState, route: str, tracer: Tracer) -> AgentState:
        t0 = time.perf_counter()
        state = run_responder(state, self.config)
        tracer.log(
            node="responder",
            route=route,
            output_summary=f"limitations={len(state.final_response.limitations) if state.final_response else 0}",
            decision_reason=state.stop_reason or "completed",
            latency_ms=(time.perf_counter() - t0) * 1000,
        )
        return state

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
