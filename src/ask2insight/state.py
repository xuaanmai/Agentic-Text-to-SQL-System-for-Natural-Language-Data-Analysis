"""Pydantic v2 state and domain models for Ask2Insight."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr, model_validator


class RouteDecision(BaseModel):
    """Result of Stage 0 query routing."""

    route: Literal["sql_only", "analysis", "chart_only", "clarify", "out_of_scope"]
    complexity: int = Field(default=2, ge=1, le=3)
    clarify_question: str | None = None
    reason: str = ""


class ColumnInfo(BaseModel):
    """Metadata for a single database column."""

    name: str
    dtype: str
    nullable: bool = True


class TableInfo(BaseModel):
    """Metadata and DDL for a single DuckDB table."""

    name: str
    columns: list[ColumnInfo] = Field(default_factory=list)
    row_count: int = 0
    ddl: str = ""


class ColumnProfile(BaseModel):
    """Statistical profile of a column for schema grounding."""

    table: str
    column: str
    distinct_count: int = 0
    top_values: list[Any] = Field(default_factory=list)
    null_rate: float = 0.0
    min_val: Any | None = None
    max_val: Any | None = None


class SchemaContext(BaseModel):
    """Grounded schema context for a dataset."""

    dataset_id: str
    schema_hash: str = ""
    tables: list[TableInfo] = Field(default_factory=list)
    profiles: list[ColumnProfile] = Field(default_factory=list)

    def table_names(self) -> list[str]:
        """Return the list of table names in this schema context."""
        return [t.name for t in self.tables]


class Task(BaseModel):
    """A single SQL or Python analytical task in an execution plan."""

    id: str
    type: Literal["sql", "python"] = "sql"
    question: str
    depends_on: list[str] = Field(default_factory=list)
    expected_columns: list[str] = Field(default_factory=list)
    status: Literal["pending", "running", "done", "failed", "skipped"] = "pending"
    attempts: int = 0
    sql: str | None = None
    sql_hashes: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    evidence_id: str | None = None


class Plan(BaseModel):
    """DAG-validated analytical execution plan."""

    goal: str
    tasks: list[Task] = Field(default_factory=list)
    success_criteria: list[str] = Field(default_factory=list)
    needs_insight: bool = True

    @model_validator(mode="after")
    def validate_dag(self) -> Plan:
        """Validate task count, unique IDs, dependency existence, and acyclicity."""
        if len(self.tasks) > 8:
            raise ValueError("Số lượng task không được vượt quá 8")

        task_map: dict[str, Task] = {}
        for task in self.tasks:
            if task.id in task_map:
                raise ValueError(f"Phát hiện task id trùng lặp: '{task.id}'")
            task_map[task.id] = task

        for task in self.tasks:
            for dep in task.depends_on:
                if dep not in task_map:
                    raise ValueError(
                        f"Task '{task.id}' phụ thuộc vào task không tồn tại: '{dep}'"
                    )

        # 3-color DFS: 0 = unvisited, 1 = visiting, 2 = visited
        state: dict[str, int] = {task.id: 0 for task in self.tasks}

        def dfs(node_id: str) -> None:
            state[node_id] = 1
            for dep in task_map[node_id].depends_on:
                if state[dep] == 1:
                    raise ValueError("Phát hiện phụ thuộc vòng giữa các task")
                if state[dep] == 0:
                    dfs(dep)
            state[node_id] = 2

        for task in self.tasks:
            if state[task.id] == 0:
                dfs(task.id)

        return self


class Evidence(BaseModel):
    """Persisted query or computation result used as grounded evidence."""

    id: str
    task_id: str
    sql: str | None = None
    parquet_path: str = ""
    n_rows: int = 0
    columns: list[str] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class NumberRef(BaseModel):
    """Reference linking a numeric claim back to its source evidence."""

    value: float | int | str
    evidence_id: str
    column: str
    row_key: str | None = None
    source: Literal["sql", "python"] = "sql"


class Finding(BaseModel):
    """A single analytical finding backed by NumberRef citations."""

    text: str
    derived_metric: str | None = None
    comparison: str | None = None
    refs: list[NumberRef] = Field(default_factory=list)


class Insight(BaseModel):
    """Structured 6-part analytical insight."""

    headline: str
    findings: list[Finding] = Field(min_length=1)
    anomalies: list[str] = Field(default_factory=list)
    hypotheses: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class ChartArtifact(BaseModel):
    """Generated Plotly chart artifact and its specification."""

    chart_id: str = ""
    title: str = ""
    chart_type: str = ""
    spec: dict[str, Any] = Field(default_factory=dict)
    plotly_json: str = ""
    evidence_id: str | None = None


class VerifierReport(BaseModel):
    """Output of the grounding and sufficiency verification stage."""

    grounding_ok: bool = True
    ungrounded: list[str] = Field(default_factory=list)
    interpretation_ok: bool = True
    sufficient: bool = True
    missing_questions: list[str] = Field(default_factory=list)


class BudgetState(BaseModel):
    """Runtime resource and loop counters for a single agent run."""

    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    replans: int = 0
    outer_loops: int = 0
    started_at: float = Field(default_factory=time.monotonic)
    elapsed_s: float = 0.0


class FinalResponse(BaseModel):
    """Final structured response returned to the API/CLI/UI."""

    route: str
    answer_markdown: str = ""
    insight: Insight | None = None
    charts: list[ChartArtifact] = Field(default_factory=list)
    tables_preview: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    sql_queries: list[Any] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    clarify_question: str | None = None


class AgentState(BaseModel):
    """Single source of truth for the entire Ask2Insight workflow."""

    session_id: str = ""
    dataset_id: str
    db_path: str = ""
    question: str
    raw_question: str | None = None
    conversation_history: list[dict[str, Any]] = Field(default_factory=list)
    route_decision: RouteDecision | None = None
    schema_context: SchemaContext | None = None
    plan: Plan | None = None
    evidences: dict[str, Evidence] = Field(default_factory=dict)
    prior_evidences: dict[str, Evidence] = Field(default_factory=dict)
    python_outputs: dict[str, Any] = Field(default_factory=dict)
    insight: Insight | None = None
    charts: list[ChartArtifact] = Field(default_factory=list)
    verifier_report: VerifierReport | None = None
    budget: BudgetState = Field(default_factory=BudgetState)
    final_response: FinalResponse | None = None
    stop_reason: str | None = None

    _raw_results: dict[str, Any] = PrivateAttr(default_factory=dict)

    @property
    def schema_ctx(self) -> SchemaContext | None:
        """Alias for `schema_context`."""
        return self.schema_context

    @schema_ctx.setter
    def schema_ctx(self, value: SchemaContext | None) -> None:
        self.schema_context = value

    @property
    def tasks(self) -> list[Task]:
        """Convenience view of `self.plan.tasks`."""
        return self.plan.tasks if self.plan is not None else []

    @tasks.setter
    def tasks(self, value: list[Task]) -> None:
        if self.plan is not None:
            self.plan.tasks = value
        else:
            self.plan = Plan(goal=self.question, tasks=value)

    @property
    def evidence(self) -> dict[str, Evidence]:
        """Alias for `evidences`."""
        return self.evidences

    @property
    def verifier(self) -> VerifierReport | None:
        """Alias for `verifier_report`."""
        return self.verifier_report

    @verifier.setter
    def verifier(self, value: VerifierReport | None) -> None:
        self.verifier_report = value
