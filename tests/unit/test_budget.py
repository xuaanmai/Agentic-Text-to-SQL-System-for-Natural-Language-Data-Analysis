"""Unit tests for BudgetController and SQL normalization hashing."""

from __future__ import annotations

import time

from ask2insight.budget import BudgetController
from ask2insight.config import LimitsConfig
from ask2insight.state import BudgetState


def test_budget_exceeds_max_llm_calls() -> None:
    bc = BudgetController(limits=LimitsConfig(max_llm_calls=2), state=BudgetState())
    bc.record_llm_call(10, 5)
    bc.record_llm_call(10, 5)
    assert bc.check() is None

    bc.record_llm_call(10, 5)
    reason = bc.check()
    assert reason is not None
    assert "LLM" in reason


def test_budget_exceeds_max_tokens() -> None:
    bc = BudgetController(limits=LimitsConfig(max_tokens=100), state=BudgetState())
    bc.record_llm_call(40, 40)
    assert bc.check() is None

    bc.record_llm_call(20, 10)
    reason = bc.check()
    assert reason is not None
    assert "token" in reason


def test_budget_exceeds_max_elapsed_seconds() -> None:
    bc = BudgetController(
        limits=LimitsConfig(max_elapsed_seconds=1),
        state=BudgetState(started_at=time.monotonic() - 5.0),
    )
    reason = bc.check()
    assert reason is not None
    assert "thời gian" in reason


def test_budget_hash_sql_normalizes_whitespace_and_case() -> None:
    h1 = BudgetController.hash_sql("SELECT  a  FROM t")
    h2 = BudgetController.hash_sql("select a from t")
    assert h1 == h2
