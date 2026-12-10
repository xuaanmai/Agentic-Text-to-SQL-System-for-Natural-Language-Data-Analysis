"""Integration tests for Stage 3 Task Executor inner self-repair loop."""

from __future__ import annotations

from pathlib import Path

import pytest

import ask2insight.agents.task_executor as task_executor_mod
from ask2insight.agents.schema_grounding import run_schema_grounding
from ask2insight.agents.task_executor import run_task_executor
from ask2insight.budget import BudgetController
from ask2insight.config import load_config
from ask2insight.models.sql_generation import ArcticClient
from ask2insight.state import AgentState, Plan, RouteDecision, Task
from ask2insight.tools.schema import get_schema


def test_inner_loop_repairs_bad_column_name(temp_duckdb_path: Path) -> None:
    cfg = load_config("configs/default.yaml")
    schema = get_schema(temp_duckdb_path, dataset_id="ds_case1")
    table_name = schema.tables[0].name

    arctic = ArcticClient(
        config=cfg.arctic,
        backend="mock",
        mock_responses=[
            f'SELECT nonexistent_col FROM "{table_name}"',
            f'SELECT SUM(amount) AS total_amount FROM "{table_name}"',
        ],
    )
    state = AgentState(
        dataset_id="ds_case1",
        db_path=str(temp_duckdb_path),
        question="Tính tổng doanh thu",
        route_decision=RouteDecision(route="sql_only", complexity=1),
        plan=Plan(
            goal="Tính tổng doanh thu",
            tasks=[
                Task(
                    id="t1",
                    type="sql",
                    question="Tính tổng amount",
                    expected_columns=["total_amount"],
                )
            ],
        ),
    )
    state = run_schema_grounding(state, cfg)
    budget = BudgetController(limits=cfg.limits, state=state.budget)

    out_state, needs_replan = run_task_executor(state, None, arctic, budget, cfg)

    assert not needs_replan
    assert out_state.tasks[0].status == "done"
    assert out_state.tasks[0].attempts == 2
    assert "t1" in out_state._raw_results


def test_inner_loop_regrounds_on_empty_string_filter(
    temp_duckdb_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = load_config("configs/default.yaml")
    schema = get_schema(temp_duckdb_path, dataset_id="ds_case2")
    table_name = schema.tables[0].name

    profile_calls: list[str] = []
    orig_profile_column = task_executor_mod.profile_column

    def _spy_profile_column(*args, **kwargs):
        col = kwargs.get("column") or (args[3] if len(args) > 3 else "")
        profile_calls.append(str(col))
        return orig_profile_column(*args, **kwargs)

    monkeypatch.setattr(task_executor_mod, "profile_column", _spy_profile_column)

    arctic = ArcticClient(
        config=cfg.arctic,
        backend="mock",
        mock_responses=[
            f"SELECT order_id, amount FROM \"{table_name}\" WHERE city = 'Saigon'",
            f"SELECT order_id, amount FROM \"{table_name}\" WHERE city = 'Hồ Chí Minh'",
        ],
    )
    state = AgentState(
        dataset_id="ds_case2",
        db_path=str(temp_duckdb_path),
        question="Lọc đơn hàng ở Sài Gòn",
        route_decision=RouteDecision(route="sql_only", complexity=1),
        plan=Plan(
            goal="Lọc đơn hàng",
            tasks=[
                Task(
                    id="t1",
                    type="sql",
                    question="Lọc đơn hàng theo city",
                    expected_columns=["order_id", "amount"],
                )
            ],
        ),
    )
    state = run_schema_grounding(state, cfg)
    budget = BudgetController(limits=cfg.limits, state=state.budget)

    out_state, needs_replan = run_task_executor(state, None, arctic, budget, cfg)

    assert not needs_replan
    assert out_state.tasks[0].status == "done"
    assert out_state.tasks[0].attempts == 2
    assert "city" in profile_calls


def test_inner_loop_blocks_duplicate_sql_via_hash(
    temp_duckdb_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = load_config("configs/default.yaml")
    schema = get_schema(temp_duckdb_path, dataset_id="ds_case3")
    table_name = schema.tables[0].name

    validate_calls = 0
    orig_validate = task_executor_mod.validate_sql

    def _spy_validate(*args, **kwargs):
        nonlocal validate_calls
        validate_calls += 1
        return orig_validate(*args, **kwargs)

    monkeypatch.setattr(task_executor_mod, "validate_sql", _spy_validate)

    bad_sql = f'SELECT wrong_col FROM "{table_name}"'
    good_sql = f'SELECT order_id FROM "{table_name}"'
    arctic = ArcticClient(
        config=cfg.arctic,
        backend="mock",
        mock_responses=[bad_sql, bad_sql, good_sql],
    )
    state = AgentState(
        dataset_id="ds_case3",
        db_path=str(temp_duckdb_path),
        question="Lấy danh sách order_id",
        route_decision=RouteDecision(route="sql_only", complexity=1),
        plan=Plan(
            goal="Lấy order_id",
            tasks=[Task(id="t1", type="sql", question="Lấy order_id", expected_columns=["order_id"])],
        ),
    )
    state = run_schema_grounding(state, cfg)
    budget = BudgetController(limits=cfg.limits, state=state.budget)

    out_state, needs_replan = run_task_executor(state, None, arctic, budget, cfg)

    assert not needs_replan
    assert out_state.tasks[0].status == "done"
    assert out_state.tasks[0].attempts == 3
    # Attempt 2 generated duplicate SQL so validate_sql was skipped on attempt 2 (called twice total)
    assert validate_calls == 2
    assert any("trùng lặp" in err for err in out_state.tasks[0].errors)
