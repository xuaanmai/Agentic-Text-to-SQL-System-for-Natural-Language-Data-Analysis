"""Integration tests for Stage 6 Verifier outer loop and max_outer_loops cap."""

from __future__ import annotations

import json
from pathlib import Path

from ask2insight.agents.verifier import VerifierInterpretationOutput
from ask2insight.config import load_config
from ask2insight.graph import Ask2InsightGraph
from ask2insight.llm.base import LLMClient, LLMMessage, LLMResponse
from ask2insight.models.sql_generation import ArcticClient
from ask2insight.state import (
    AgentState,
    Finding,
    Insight,
    NumberRef,
    Plan,
    RouteDecision,
    Task,
)
from ask2insight.tools.schema import get_schema


class _OuterLoopMockLLM(LLMClient):
    """Mock LLM whose Verifier fails `fail_times` rounds before returning sufficient=True."""

    def __init__(self, fail_times: int) -> None:
        self.fail_times = fail_times
        self.verifier_calls = 0
        self.planner_calls = 0

    def complete(
        self,
        messages: list[LLMMessage],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        _ = (temperature, max_tokens)
        prompt = messages[-1].content

        if "Query Router" in prompt:
            content = RouteDecision(route="analysis", complexity=2, reason="analysis").model_dump_json()
        elif "Planner Agent" in prompt:
            self.planner_calls += 1
            if self.planner_calls == 1:
                content = Plan(
                    goal="Phân tích doanh thu",
                    tasks=[
                        Task(
                            id="t1",
                            type="sql",
                            question="Tính tổng doanh thu theo thành phố",
                            expected_columns=["city", "total_amount"],
                        )
                    ],
                    success_criteria=["Có doanh thu theo thành phố", "Có doanh thu theo danh mục"],
                ).model_dump_json()
            else:
                content = json.dumps(
                    {
                        "goal": "Phân tích doanh thu bổ sung",
                        "tasks": [
                            {
                                "id": f"t{self.planner_calls}",
                                "type": "sql",
                                "question": "Tính tổng doanh thu theo danh mục",
                                "depends_on": [],
                                "expected_columns": ["category", "total_amount"],
                            }
                        ],
                        "success_criteria": [
                            "Có doanh thu theo thành phố",
                            "Có doanh thu theo danh mục",
                        ],
                        "needs_insight": True,
                    }
                )
        elif "Result Evaluator Agent" in prompt:
            content = json.dumps({"action": "accept", "reason": "ok"})
        elif "chỉ số dẫn xuất" in prompt:
            content = json.dumps({"code": "", "description": "none"})
        elif "trực quan hóa dữ liệu" in prompt:
            content = json.dumps({"charts": []})
        elif "Data Analyst Agent" in prompt:
            content = Insight(
                headline="Tổng doanh thu đã được tổng hợp đầy đủ.",
                findings=[
                    Finding(
                        text="Đã tổng hợp số liệu từ dữ liệu bán hàng.",
                        refs=[
                            NumberRef(
                                value=12,
                                evidence_id="e1",
                                column="total_amount",
                                source="sql",
                            )
                        ],
                    )
                ],
            ).model_dump_json()
        elif "Independent Verifier Agent" in prompt:
            self.verifier_calls += 1
            if self.verifier_calls <= self.fail_times:
                content = VerifierInterpretationOutput(
                    interpretation_ok=True,
                    sufficient=False,
                    missing_questions=["Tính thêm doanh thu theo danh mục sản phẩm"],
                    reason="Thiếu tiêu chí doanh thu theo danh mục.",
                ).model_dump_json()
            else:
                content = VerifierInterpretationOutput(
                    interpretation_ok=True,
                    sufficient=True,
                    missing_questions=[],
                    reason="Đã đáp ứng đầy đủ tiêu chí.",
                ).model_dump_json()
        else:
            content = "{}"

        return LLMResponse(content=content, model="mock", prompt_tokens=15, completion_tokens=10)


def test_outer_loop_verifier_passes_on_round_2(
    temp_duckdb_path: Path,
    tmp_path: Path,
) -> None:
    cfg = load_config("configs/default.yaml")
    cfg.data_dir = str(tmp_path)
    cfg.limits.max_outer_loops = 2

    table_name = get_schema(temp_duckdb_path, dataset_id="ds_ol").tables[0].name
    arctic = ArcticClient(
        config=cfg.arctic,
        backend="mock",
        mock_responses={
            "thành phố": f'SELECT city, SUM(amount) AS total_amount FROM "{table_name}" GROUP BY city',
            "danh mục": f'SELECT category, SUM(amount) AS total_amount FROM "{table_name}" GROUP BY category',
        },
    )
    llm = _OuterLoopMockLLM(fail_times=1)
    graph = Ask2InsightGraph(config=cfg, llm_client=llm, arctic_client=arctic)
    state = AgentState(
        session_id="sess_ol_ok",
        dataset_id="ds_ol",
        db_path=str(temp_duckdb_path),
        question="Phân tích doanh thu theo thành phố và danh mục",
    )

    out = graph.run(state)

    assert llm.verifier_calls == 2
    assert out.budget.outer_loops == 1
    assert out.verifier is not None and out.verifier.sufficient is True
    assert len(out.evidence) == 2


def test_outer_loop_stops_at_max_outer_loops_2(
    temp_duckdb_path: Path,
    tmp_path: Path,
) -> None:
    cfg = load_config("configs/default.yaml")
    cfg.data_dir = str(tmp_path)
    cfg.limits.max_outer_loops = 2

    table_name = get_schema(temp_duckdb_path, dataset_id="ds_ol_cap").tables[0].name
    arctic = ArcticClient(
        config=cfg.arctic,
        backend="mock",
        mock_responses={
            "thành phố": f'SELECT city, SUM(amount) AS total_amount FROM "{table_name}" GROUP BY city',
            "danh mục": f'SELECT category, SUM(amount) AS total_amount FROM "{table_name}" GROUP BY category',
        },
    )
    llm = _OuterLoopMockLLM(fail_times=99)
    graph = Ask2InsightGraph(config=cfg, llm_client=llm, arctic_client=arctic)
    state = AgentState(
        session_id="sess_ol_cap",
        dataset_id="ds_ol_cap",
        db_path=str(temp_duckdb_path),
        question="Phân tích doanh thu",
    )

    out = graph.run(state)

    # Initial pass + 2 outer loops = 3 verifier calls total, capped at max_outer_loops == 2
    assert out.budget.outer_loops == 2
    assert llm.verifier_calls == 3
    assert out.final_response is not None
