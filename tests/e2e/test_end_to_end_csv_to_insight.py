"""End-to-end test: CSV upload via DatasetRegistry -> Ask2InsightGraph.run() -> Replay Trace."""

from __future__ import annotations

import json
from pathlib import Path

from ask2insight.agents.verifier import VerifierInterpretationOutput
from ask2insight.config import load_config
from ask2insight.graph import Ask2InsightGraph
from ask2insight.ingestion.dataset_registry import DatasetRegistry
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
from scripts.replay_session import replay_session


class _E2EMockLLM(LLMClient):
    def complete(
        self,
        messages: list[LLMMessage],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        _ = (temperature, max_tokens)
        prompt = messages[-1].content

        if "Query Router" in prompt:
            content = RouteDecision(route="analysis", complexity=2, reason="e2e").model_dump_json()
        elif "Planner Agent" in prompt:
            content = Plan(
                goal="Phân tích doanh thu theo khu vực",
                tasks=[
                    Task(
                        id="t1",
                        type="sql",
                        question="Tính tổng doanh thu theo khu vực",
                        expected_columns=["region", "total_rev"],
                    )
                ],
                success_criteria=["Có tổng doanh thu từng khu vực"],
            ).model_dump_json()
        elif "Result Evaluator Agent" in prompt:
            content = json.dumps({"action": "accept", "reason": "ok"})
        elif "chỉ số dẫn xuất" in prompt:
            content = json.dumps({"code": "", "description": "none"})
        elif "trực quan hóa dữ liệu" in prompt:
            content = json.dumps(
                {
                    "charts": [
                        {
                            "chart_type": "bar",
                            "evidence_id": "e1",
                            "x": "region",
                            "y": "total_rev",
                            "title": "Doanh thu theo khu vực",
                        }
                    ]
                }
            )
        elif "Data Analyst Agent" in prompt:
            content = Insight(
                headline="Khu vực South dẫn đầu với doanh thu 400.0 trên tổng 600.0.",
                findings=[
                    Finding(
                        text="South đạt 400.0 và North đạt 200.0.",
                        derived_metric="Tổng doanh thu = 600.0",
                        comparison="South cao hơn North",
                        refs=[
                            NumberRef(
                                value=400.0,
                                evidence_id="e1",
                                column="total_rev",
                                row_key="South",
                                source="sql",
                            ),
                            NumberRef(
                                value=200.0,
                                evidence_id="e1",
                                column="total_rev",
                                row_key="North",
                                source="sql",
                            ),
                        ],
                    )
                ],
                anomalies=["Chênh lệch giữa South và North khá lớn."],
                hypotheses=["South có tập khách hàng doanh nghiệp lớn hơn."],
                recommendations=["Mở rộng chiến dịch bán hàng tại North."],
                limitations=["Dữ liệu mẫu quy mô nhỏ."],
            ).model_dump_json()
        elif "Independent Verifier Agent" in prompt:
            content = VerifierInterpretationOutput(
                interpretation_ok=True,
                sufficient=True,
                missing_questions=[],
                reason="Đạt đầy đủ tiêu chí và số liệu chính xác.",
            ).model_dump_json()
        else:
            content = "{}"

        return LLMResponse(content=content, model="mock-e2e", prompt_tokens=20, completion_tokens=15)


def test_end_to_end_csv_to_insight_and_trace_replay(tmp_path: Path) -> None:
    cfg = load_config("configs/default.yaml")
    cfg.data_dir = str(tmp_path)

    registry = DatasetRegistry(tmp_path / "datasets")
    csv_bytes = b"order_id,region,revenue\n1,South,250.0\n2,South,150.0\n3,North,200.0\n"
    meta = registry.create_dataset("Regional Sales", [("sales.csv", csv_bytes)])
    table_name = meta.tables[0].table_name
    db_path = registry.get_db_path(meta.dataset_id)

    arctic = ArcticClient(
        config=cfg.arctic,
        backend="mock",
        mock_responses=[
            f'SELECT region, SUM(revenue) AS total_rev FROM "{table_name}" GROUP BY region'
        ],
    )
    graph = Ask2InsightGraph(config=cfg, llm_client=_E2EMockLLM(), arctic_client=arctic)
    state = AgentState(
        session_id="sess_e2e_01",
        dataset_id=meta.dataset_id,
        db_path=str(db_path),
        question="Phân tích doanh thu theo khu vực",
    )

    out = graph.run(state)

    assert out.verifier is not None
    assert out.verifier.grounding_ok is True
    assert out.verifier.sufficient is True

    assert out.final_response is not None
    assert out.final_response.insight is not None
    ins = out.final_response.insight
    assert ins.headline
    assert len(ins.findings) >= 1
    assert len(ins.anomalies) >= 1
    assert len(ins.hypotheses) >= 1
    assert len(ins.recommendations) >= 1
    assert len(ins.limitations) >= 1
    assert len(out.final_response.charts) == 1

    trace_file = tmp_path / "traces" / "sess_e2e_01.jsonl"
    assert trace_file.exists()
    replay_summary = replay_session(trace_file, verbose=False)
    assert replay_summary["total_steps"] >= 6
    assert replay_summary["total_tokens"] > 0
