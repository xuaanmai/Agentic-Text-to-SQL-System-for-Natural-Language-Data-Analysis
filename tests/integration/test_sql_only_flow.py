"""Integration test for the v1 `sql_only` end-to-end flow."""

from __future__ import annotations

from pathlib import Path

from ask2insight.config import load_config
from ask2insight.graph import Ask2InsightGraph
from ask2insight.models.sql_generation import ArcticClient
from ask2insight.state import AgentState
from ask2insight.tools.schema import get_schema


def test_sql_only_flow_end_to_end(temp_duckdb_path: Path) -> None:
    cfg = load_config("configs/default.yaml")
    schema = get_schema(temp_duckdb_path, dataset_id="ds_integ")
    table_name = schema.tables[0].name

    arctic = ArcticClient(
        config=cfg.arctic,
        backend="mock",
        mock_responses=[
            f'<think>Select all orders</think><answer>\n```sql\nSELECT order_id, city, amount FROM "{table_name}"\n```\n</answer>'
        ],
    )
    graph = Ask2InsightGraph(config=cfg, arctic_client=arctic)
    state = AgentState(
        dataset_id="ds_integ",
        db_path=str(temp_duckdb_path),
        question="Liệt kê các đơn hàng kèm thành phố và số tiền",
    )

    out = graph.run_sql_only(state)

    assert out.final_response is not None
    assert out.final_response.route == "sql_only"
    assert len(out.final_response.sql_queries) == 1

    executed_sql = out.final_response.sql_queries[0]["sql"]
    assert f"LIMIT {cfg.limits.sql_only_preview_rows}" in executed_sql

    preview_rows = out.final_response.tables_preview["ev_sql_1"]
    assert len(preview_rows) == min(12, cfg.limits.sql_only_preview_rows)
    assert set(preview_rows[0].keys()) == {"order_id", "city", "amount"}


def test_sql_only_flow_self_repair_recovers_from_errors(temp_duckdb_path: Path) -> None:
    cfg = load_config("configs/default.yaml")
    schema = get_schema(temp_duckdb_path, dataset_id="ds_repair")
    table_name = schema.tables[0].name

    arctic = ArcticClient(
        config=cfg.arctic,
        backend="mock",
        mock_responses=[
            "SELECT * FROM wrong_table",
            f'SELECT nonexistent_col FROM "{table_name}"',
            f'SELECT order_id, amount FROM "{table_name}"',
        ],
    )
    graph = Ask2InsightGraph(config=cfg, arctic_client=arctic)
    state = AgentState(
        dataset_id="ds_repair",
        db_path=str(temp_duckdb_path),
        question="Lấy order_id và amount",
    )

    out = graph.run_sql_only(state)

    assert out.stop_reason is None
    assert out.final_response is not None
    assert len(out.final_response.sql_queries) == 1
    assert out.evidences["ev_sql_1"].summary["attempts"] == 3
    assert len(out.final_response.tables_preview["ev_sql_1"]) == min(
        12, cfg.limits.sql_only_preview_rows
    )
