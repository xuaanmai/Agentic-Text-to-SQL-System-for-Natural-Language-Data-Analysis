"""Integration test for Stage 0 -> Stage 5 multi-task analysis workflow."""

from __future__ import annotations

import json
from pathlib import Path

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


class _StageMockLLM(LLMClient):
    """Thread-safe prompt-aware mock LLM for Stage 0 -> Stage 5 integration tests."""

    def complete(
        self,
        messages: list[LLMMessage],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        _ = (temperature, max_tokens)
        prompt = messages[-1].content

        if "Query Router" in prompt:
            content = RouteDecision(
                route="analysis",
                complexity=2,
                reason="Phân tích đa chiều theo thành phố và danh mục.",
            ).model_dump_json()
        elif "Planner Agent" in prompt:
            content = Plan(
                goal="Phân tích doanh thu theo thành phố và danh mục sản phẩm",
                tasks=[
                    Task(
                        id="t1",
                        type="sql",
                        question="Tính tổng doanh thu theo từng thành phố",
                        depends_on=[],
                        expected_columns=["city", "total_amount"],
                    ),
                    Task(
                        id="t2",
                        type="sql",
                        question="Tính tổng doanh thu theo từng danh mục sản phẩm",
                        depends_on=[],
                        expected_columns=["category", "total_amount"],
                    ),
                    Task(
                        id="t3",
                        type="python",
                        question="Tính tổng doanh thu toàn hệ thống và tỷ trọng nhóm cao nhất",
                        depends_on=["t1", "t2"],
                    ),
                ],
                success_criteria=[
                    "Có tổng doanh thu theo thành phố",
                    "Có tổng doanh thu theo danh mục",
                ],
                needs_insight=True,
            ).model_dump_json()
        elif "Result Evaluator Agent" in prompt:
            content = json.dumps({"action": "accept", "reason": "Kết quả hợp lệ."})
        elif "Task:" in prompt and "dfs" in prompt:
            content = json.dumps(
                {
                    "code": (
                        "total_city = float(dfs['e1']['total_amount'].sum())\n"
                        "top_cat = float(dfs['e2']['total_amount'].max())\n"
                        "result = {'grand_total': total_city, 'top_category_amount': top_cat}\n"
                    ),
                    "description": "Tổng doanh thu và danh mục cao nhất",
                }
            )
        elif "chỉ số dẫn xuất" in prompt:
            content = json.dumps({"code": "", "description": "Không cần tính thêm"})
        elif "trực quan hóa dữ liệu" in prompt:
            content = json.dumps(
                {
                    "charts": [
                        {
                            "chart_type": "bar",
                            "evidence_id": "e1",
                            "x": "city",
                            "y": "total_amount",
                            "title": "Doanh thu theo thành phố",
                            "x_label": "Thành phố",
                            "y_label": "Doanh thu",
                        }
                    ]
                }
            )
        elif "Data Analyst Agent" in prompt:
            content = Insight(
                headline="Electronics là danh mục dẫn đầu về doanh thu trên toàn hệ thống.",
                findings=[
                    Finding(
                        text="Tổng doanh thu đã được tổng hợp đầy đủ theo thành phố và danh mục.",
                        derived_metric="Tỷ trọng nhóm cao nhất > 50%",
                        comparison="Cao hơn nhóm đứng thứ hai",
                        refs=[
                            NumberRef(
                                value=8900.0,
                                evidence_id="e2",
                                column="total_amount",
                                row_key="Electronics",
                                source="sql",
                            )
                        ],
                    )
                ],
                anomalies=["Tên thành phố Hồ Chí Minh xuất hiện dưới 3 biến thể (Hồ Chí Minh, HCM, TP.HCM)."],
                hypotheses=["Dữ liệu nhập tay chưa chuẩn hóa mã thành phố."],
                recommendations=["Chuẩn hóa danh mục thành phố trước khi tổng hợp báo cáo định kỳ."],
                limitations=["Dữ liệu mẫu gồm 12 đơn hàng, chưa có cột thời gian giao dịch."],
            ).model_dump_json()
        else:
            content = "{}"

        return LLMResponse(
            content=content,
            model="mock-llm",
            prompt_tokens=20,
            completion_tokens=15,
        )


def test_multi_task_analysis_stage0_to_stage5(
    temp_duckdb_path: Path,
    tmp_path: Path,
) -> None:
    cfg = load_config("configs/default.yaml")
    cfg.data_dir = str(tmp_path)

    schema = get_schema(temp_duckdb_path, dataset_id="ds_multi")
    table_name = schema.tables[0].name

    arctic = ArcticClient(
        config=cfg.arctic,
        backend="mock",
        mock_responses={
            "thành phố": (
                f'SELECT city, SUM(amount) AS total_amount FROM "{table_name}" GROUP BY city'
            ),
            "danh mục": (
                f'SELECT category, SUM(amount) AS total_amount FROM "{table_name}" GROUP BY category'
            ),
        },
    )
    graph = Ask2InsightGraph(
        config=cfg,
        llm_client=_StageMockLLM(),
        arctic_client=arctic,
    )
    state = AgentState(
        session_id="sess_multi_1",
        dataset_id="ds_multi",
        db_path=str(temp_duckdb_path),
        question="Phân tích doanh thu theo thành phố và danh mục sản phẩm",
    )

    out = graph.run(state)

    assert out.stop_reason is None
    assert out.route_decision is not None and out.route_decision.route == "analysis"
    assert len(out.tasks) == 3
    assert all(t.status == "done" for t in out.tasks)
    assert len(out.evidence) == 2
    assert all(Path(ev.parquet_path).exists() for ev in out.evidence.values())
    assert "t3" in out.python_outputs
    assert out.python_outputs["t3"]["result"]["grand_total"] > 0
    assert len(out.charts) == 1
    assert "data" in json.loads(out.charts[0].plotly_json)
    assert out.insight is not None
    assert out.insight.headline
    assert len(out.insight.findings) >= 1
    assert len(out.insight.anomalies) >= 1
    assert len(out.insight.hypotheses) >= 1
    assert len(out.insight.recommendations) >= 1
    assert len(out.insight.limitations) >= 1
    assert out.final_response is not None
    assert out.final_response.insight is not None
    assert len(out.final_response.charts) == 1
