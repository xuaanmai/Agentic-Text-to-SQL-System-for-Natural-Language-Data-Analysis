"""Unit tests for Plotly chart generation tool (`make_chart`)."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from ask2insight.state import Evidence
from ask2insight.tools.chart import ChartSpec, make_chart


def test_make_chart_bar_and_line_valid(tmp_path: Path) -> None:
    pq = tmp_path / "e1.parquet"
    pd.DataFrame(
        {
            "month": ["2025-01", "2025-02", "2025-03"],
            "revenue": [120.0, 180.0, 240.0],
        }
    ).to_parquet(pq, index=False)
    ev = Evidence(
        id="e1",
        task_id="t1",
        parquet_path=str(pq),
        n_rows=3,
        columns=["month", "revenue"],
    )

    bar_res = make_chart(
        ChartSpec(
            chart_type="bar",
            evidence_id="e1",
            x="month",
            y="revenue",
            title="Doanh thu theo tháng (Bar)",
            x_label="Tháng",
            y_label="Doanh thu",
            unit="triệu",
        ),
        ev,
    )
    assert bar_res.ok
    bar_fig = json.loads(bar_res.data.plotly_json)
    assert "data" in bar_fig and "layout" in bar_fig

    line_res = make_chart(
        ChartSpec(
            chart_type="line",
            evidence_id="e1",
            x="month",
            y="revenue",
            title="Xu hướng doanh thu (Line)",
            x_label="Tháng",
            y_label="Doanh thu",
        ),
        ev,
    )
    assert line_res.ok
    line_fig = json.loads(line_res.data.plotly_json)
    assert "data" in line_fig and "layout" in line_fig


def test_make_chart_invalid_column_returns_error(tmp_path: Path) -> None:
    pq = tmp_path / "e1.parquet"
    pd.DataFrame({"city": ["HCM", "HN"], "revenue": [100.0, 200.0]}).to_parquet(pq, index=False)
    ev = Evidence(
        id="e1",
        task_id="t1",
        parquet_path=str(pq),
        n_rows=2,
        columns=["city", "revenue"],
    )

    res = make_chart(
        ChartSpec(
            chart_type="bar",
            evidence_id="e1",
            x="nonexistent_col",
            y="revenue",
            title="Invalid",
        ),
        ev,
    )
    assert not res.ok
    assert res.error is not None
    assert res.error.code == "INVALID_CHART_COLUMN"
