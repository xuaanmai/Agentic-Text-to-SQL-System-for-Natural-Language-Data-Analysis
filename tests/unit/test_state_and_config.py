"""Unit tests for configuration loading and Pydantic state models."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from ask2insight.config import AppConfig, load_config
from ask2insight.state import Plan, Task


def test_load_config_reads_default_yaml(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ask2insight.config.load_dotenv", lambda *a, **kw: False)
    for env_var in (
        "LLM_PROVIDER",
        "LLM_MODEL",
        "LLM_BASE_URL",
        "ARCTIC_BACKEND",
        "ARCTIC_BASE_URL",
        "SQL_GENERATE_MODEL_BACKEND",
        "SQL_GENERATE_MODEL_BASE_URL",
        "SQL_GENERATE_MODEL_NAME",
        "DATA_DIR",
    ):
        monkeypatch.delenv(env_var, raising=False)

    cfg = load_config("configs/default.yaml")
    assert isinstance(cfg, AppConfig)
    assert cfg.llm.provider == "openai"
    assert cfg.llm.model == "gpt-4o-mini"
    assert cfg.arctic.backend == "vllm"
    assert cfg.limits.max_tasks == 8
    assert cfg.limits.sql_dialect == "duckdb"
    assert cfg.ingestion.max_file_size_mb == 200
    assert cfg.guardrails.enable_pii_masking is True
    assert "email" in cfg.guardrails.pii_column_patterns


def test_plan_valid_dag_passes() -> None:
    plan = Plan(
        goal="Phân tích doanh thu theo khu vực",
        tasks=[
            Task(id="t1", question="Tổng doanh thu theo tháng"),
            Task(id="t2", question="Top 5 khu vực", depends_on=["t1"]),
        ],
    )
    assert len(plan.tasks) == 2


def test_plan_rejects_more_than_8_tasks() -> None:
    tasks = [Task(id=f"t{i}", question=f"Question {i}") for i in range(1, 10)]
    with pytest.raises(ValidationError, match="vượt quá 8"):
        Plan(goal="Too many tasks", tasks=tasks)


def test_plan_rejects_cycle() -> None:
    with pytest.raises(ValidationError, match="phụ thuộc vòng"):
        Plan(
            goal="Cyclic plan",
            tasks=[
                Task(id="t1", question="Q1", depends_on=["t2"]),
                Task(id="t2", question="Q2", depends_on=["t1"]),
            ],
        )


def test_plan_rejects_missing_dependency() -> None:
    with pytest.raises(ValidationError, match="t99"):
        Plan(
            goal="Missing dep",
            tasks=[
                Task(id="t1", question="Q1", depends_on=["t99"]),
            ],
        )
