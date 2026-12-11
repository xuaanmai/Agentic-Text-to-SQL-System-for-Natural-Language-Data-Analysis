"""Unit tests for Stage 0 Query Router (`run_router`)."""

from __future__ import annotations

from pathlib import Path

import pytest

from ask2insight.agents.router import run_router
from ask2insight.budget import BudgetController
from ask2insight.llm.base import LLMClient, LLMMessage, LLMResponse
from ask2insight.memory.session import SessionStore
from ask2insight.state import AgentState, Evidence, FinalResponse, RouteDecision


class _MockLLM(LLMClient):
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls = 0

    def complete(
        self,
        messages: list[LLMMessage],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        _ = (messages, temperature, max_tokens)
        self.calls += 1
        content = self._responses.pop(0) if self._responses else "{}"
        return LLMResponse(
            content=content,
            model="mock-llm",
            prompt_tokens=20,
            completion_tokens=10,
        )


@pytest.mark.parametrize(
    ("route", "complexity", "clarify_q"),
    [
        ("sql_only", 1, None),
        ("analysis", 3, None),
        ("chart_only", 2, None),
        ("clarify", 1, "Bạn muốn xem chỉ số nào?"),
        ("out_of_scope", 1, None),
    ],
)
def test_router_all_five_routes(
    route: str,
    complexity: int,
    clarify_q: str | None,
) -> None:
    payload = RouteDecision(
        route=route,  # type: ignore[arg-type]
        complexity=complexity,
        clarify_question=clarify_q,
        reason=f"route={route}",
    ).model_dump_json()

    llm = _MockLLM([payload])
    budget = BudgetController()
    state = AgentState(dataset_id="ds1", question="Test question")

    out = run_router(state, llm, budget)

    assert out.route_decision is not None
    assert out.route_decision.route == route
    assert out.route_decision.complexity == complexity
    assert out.route_decision.clarify_question == clarify_q
    assert budget.state.llm_calls == 1


def test_router_fallback_on_repeated_invalid_json() -> None:
    llm = _MockLLM(["not a json", "{broken: json"])
    budget = BudgetController()
    state = AgentState(dataset_id="ds1", question="Doanh thu quý này?")

    out = run_router(state, llm, budget)

    assert llm.calls == 2
    assert out.route_decision is not None
    assert out.route_decision.route == "analysis"
    assert out.route_decision.complexity == 2
    assert out.route_decision.reason == "json_parse_fallback"


def test_router_prevents_consecutive_clarify_loop() -> None:
    payload = RouteDecision(
        route="clarify",
        complexity=1,
        clarify_question="Bạn muốn biết thông tin chi tiết về cột nào?",
        reason="vẫn chưa rõ",
    ).model_dump_json()

    llm = _MockLLM([payload])
    budget = BudgetController()
    state = AgentState(
        dataset_id="ds1",
        question="ý nghĩa các cột",
        conversation_history=[
            {"role": "user", "content": "bộ dữ liệu này về cái gì?", "route": "clarify"},
            {
                "role": "assistant",
                "content": "Bạn muốn biết thông tin chi tiết nào?",
                "route": "clarify",
            },
        ],
    )

    out = run_router(state, llm, budget)

    assert out.route_decision is not None
    assert out.route_decision.route == "analysis"
    assert out.route_decision.clarify_question is None
    assert out.route_decision.reason == "auto_resolve_consecutive_clarify"


def test_session_store_no_clarify_snowball_and_supports_cancel(tmp_path: Path) -> None:
    store = SessionStore(sessions_dir=tmp_path / "sessions", persist=True)

    # Turn 1: business question triggers clarify
    s1 = store.build_agent_state("sess1", "ds1", "db.duckdb", "Tình hình kinh doanh thế nào?")
    s1.route_decision = RouteDecision(
        route="clarify",
        complexity=1,
        clarify_question="Bạn muốn xem chỉ số nào?",
    )
    s1.final_response = FinalResponse(
        route="clarify",
        answer_markdown="Bạn muốn xem chỉ số nào?",
        clarify_question="Bạn muốn xem chỉ số nào?",
    )
    rec1 = store.save_turn("sess1", s1)
    assert rec1.pending_clarify is True

    # Turn 2: user answers clarify -> merged once, clean raw_question stored, pending_clarify reset
    s2 = store.build_agent_state(
        "sess1", "ds1", "db.duckdb", "tổng doanh thu", is_clarify_reply=True
    )
    assert s2.question == "Tình hình kinh doanh thế nào? (Làm rõ: tổng doanh thu)"
    assert s2.raw_question == "tổng doanh thu"
    s2.route_decision = RouteDecision(route="clarify", complexity=1, clarify_question="Kỳ nào?")
    s2.final_response = FinalResponse(route="clarify", answer_markdown="Kỳ nào?")
    rec2 = store.save_turn("sess1", s2)
    assert rec2.pending_clarify is False
    assert [t.content for t in rec2.history if t.role == "user"] == [
        "Tình hình kinh doanh thế nào?",
        "tổng doanh thu",
    ]

    # Turn 3: if another session has pending_clarify=True and user sends normal /query (cancel)
    s3 = store.build_agent_state("sess2", "ds1", "db.duckdb", "ping")
    s3.route_decision = RouteDecision(route="clarify", complexity=1, clarify_question="Hỏi gì?")
    s3.final_response = FinalResponse(route="clarify", answer_markdown="Hỏi gì?")
    store.save_turn("sess2", s3)

    s4 = store.build_agent_state(
        "sess2",
        "ds1",
        "db.duckdb",
        "bộ dữ liệu này về cái gì?",
        is_clarify_reply=False,
    )
    assert s4.question == "bộ dữ liệu này về cái gì?"
    assert store.get("sess2").pending_clarify is False  # type: ignore[union-attr]

    # Turn 4: prior evidences are stored in prior_evidences, never leaked into fresh state.evidences
    s4.evidences["e1"] = Evidence(id="e1", task_id="t1", sql="SELECT 1", n_rows=1, columns=["a"])
    store.save_turn("sess2", s4)
    s5 = store.build_agent_state("sess2", "ds1", "db.duckdb", "câu hỏi mới")
    assert s5.evidences == {}
    assert "e1" in s5.prior_evidences
