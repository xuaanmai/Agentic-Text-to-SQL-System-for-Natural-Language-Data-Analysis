"""Workflow orchestrator graph (v1) for Ask2Insight."""

from __future__ import annotations

from ask2insight.agents.responder import run_responder
from ask2insight.agents.schema_grounding import run_schema_grounding
from ask2insight.config import AppConfig
from ask2insight.llm.base import LLMClient
from ask2insight.models.sql_generation import ArcticClient
from ask2insight.state import AgentState, Evidence, RouteDecision
from ask2insight.tools.sql_exec import execute_sql
from ask2insight.tools.sql_generate import generate_sql
from ask2insight.tools.sql_validate import validate_sql


class Ask2InsightGraph:
    """Main orchestrator wiring schema grounding, SQL tools, and responder."""

    def __init__(
        self,
        config: AppConfig | None = None,
        llm_client: LLMClient | None = None,
        arctic_client: ArcticClient | None = None,
    ) -> None:
        self.config = config or AppConfig()
        self.llm_client = llm_client
        self.arctic_client = arctic_client or ArcticClient(self.config.arctic)

    def run_sql_only(self, state: AgentState) -> AgentState:
        """Execute the v1 `sql_only` pipeline and populate `state.final_response`."""
        if state.route_decision is None:
            state.route_decision = RouteDecision(
                route="sql_only",
                complexity=1,
                reason="run_sql_only",
            )

        state = run_schema_grounding(state, self.config)
        assert state.schema_ctx is not None

        gen_res = generate_sql(
            arctic=self.arctic_client,
            question=state.question,
            schema_ctx=state.schema_ctx,
        )
        if not gen_res.ok:
            state.stop_reason = (
                gen_res.error.message if gen_res.error else "Không thể sinh câu SQL."
            )
            return run_responder(state, self.config)

        preview_limit = self.config.limits.sql_only_preview_rows
        raw_sql = str(gen_res.data["sql"])
        val_res = validate_sql(
            sql=raw_sql,
            schema_ctx=state.schema_ctx,
            max_result_rows=preview_limit,
        )
        if not val_res.ok:
            state.stop_reason = (
                val_res.error.message if val_res.error else "Câu SQL không hợp lệ."
            )
            return run_responder(state, self.config)

        validated_sql = str(val_res.data)
        exec_res = execute_sql(
            db_path=state.db_path,
            sql=validated_sql,
            timeout_s=float(self.config.limits.query_timeout_seconds),
            max_result_rows=preview_limit,
        )
        if not exec_res.ok:
            state.stop_reason = (
                exec_res.error.message if exec_res.error else "Thực thi SQL thất bại."
            )
            return run_responder(state, self.config)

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
            },
        )
        state.evidences[evidence.id] = evidence
        return run_responder(state, self.config)
