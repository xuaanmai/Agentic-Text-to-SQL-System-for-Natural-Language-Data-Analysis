"""Unit tests for Stage 0 Query Router (`run_router`)."""

from __future__ import annotations

import pytest

from ask2insight.agents.router import run_router
from ask2insight.budget import BudgetController
from ask2insight.llm.base import LLMClient, LLMMessage, LLMResponse
from ask2insight.state import AgentState, RouteDecision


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
