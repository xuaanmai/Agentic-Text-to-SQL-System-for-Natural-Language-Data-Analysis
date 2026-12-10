"""Comprehensive Plotly chart generation tool backed by Evidence Parquet files."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from pydantic import BaseModel

from ask2insight.state import ChartArtifact, Evidence
from ask2insight.tools.base import BaseTool, ToolResult

ChartType = Literal[
    "bar",
    "line",
    "area",
    "scatter",
    "pie",
    "box",
    "histogram",
    "heatmap",
    "combo",
]


class ChartSpec(BaseModel):
    """Specification for generating a Plotly chart from an Evidence table."""

    chart_type: ChartType
    evidence_id: str
    x: str
    y: str | list[str] | None = None
    y2: str | None = None
    color: str | None = None
    z: str | None = None
    size: str | None = None
    barmode: Literal["group", "stack", "relative"] = "group"
    orientation: Literal["v", "h"] = "v"
    hole: float = 0.0
    top_n: int | None = None
    title: str
    x_label: str = ""
    y_label: str = ""
    y2_label: str = ""
    unit: str | None = None
    y2_unit: str | None = None


def _collect_requested_columns(spec: ChartSpec) -> list[str]:
    cols = [spec.x]
    if isinstance(spec.y, list):
        cols.extend(spec.y)
    elif isinstance(spec.y, str):
        cols.append(spec.y)
    for opt in (spec.y2, spec.color, spec.z, spec.size):
        if opt:
            cols.append(opt)
    return cols


def _format_axis_label(label: str, fallback: str, unit: str | None) -> str:
    base = label or fallback
    return f"{base} ({unit})" if unit else base


def _maybe_sort_x(df: pd.DataFrame, x_col: str) -> pd.DataFrame:
    series = df[x_col]
    if pd.api.types.is_numeric_dtype(series) or pd.api.types.is_datetime64_any_dtype(series):
        return df.sort_values(by=x_col, kind="mergesort")
    try:
        parsed = pd.to_datetime(series, errors="raise")
        return df.assign(_sort_key=parsed).sort_values(by="_sort_key", kind="mergesort").drop(
            columns=["_sort_key"]
        )
    except (ValueError, TypeError):
        return df


def _apply_top_n(df: pd.DataFrame, spec: ChartSpec) -> pd.DataFrame:
    if not spec.top_n or spec.top_n <= 0 or not isinstance(spec.y, str):
        return df
    if len(df) <= spec.top_n or not pd.api.types.is_numeric_dtype(df[spec.y]):
        return df

    sorted_df = df.sort_values(by=spec.y, ascending=False)
    top_df = sorted_df.head(spec.top_n)
    if spec.chart_type == "pie":
        rest_sum = float(sorted_df.iloc[spec.top_n :][spec.y].sum())
        if rest_sum > 0:
            other_row = {col: None for col in df.columns}
            other_row[spec.x] = "Khác"
            other_row[spec.y] = rest_sum
            return pd.concat([top_df, pd.DataFrame([other_row])], ignore_index=True)
    return top_df


def _build_combo_figure(
    df: pd.DataFrame,
    spec: ChartSpec,
    x_title: str,
    y1_title: str,
    y2_title: str,
) -> go.Figure:
    assert isinstance(spec.y, str) and isinstance(spec.y2, str)
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(
        go.Bar(x=df[spec.x], y=df[spec.y], name=y1_title),
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(x=df[spec.x], y=df[spec.y2], name=y2_title, mode="lines+markers"),
        secondary_y=True,
    )
    fig.update_layout(title=spec.title, xaxis_title=x_title)
    fig.update_yaxes(title_text=y1_title, secondary_y=False)
    fig.update_yaxes(title_text=y2_title, secondary_y=True)
    return fig


def make_chart(spec: ChartSpec, evidence: Evidence) -> ToolResult:
    """Validate chart columns against `evidence` Parquet and render a Plotly ChartArtifact."""
    pq_path = Path(evidence.parquet_path)
    if not evidence.parquet_path or not pq_path.exists():
        return ToolResult.fail(
            code="EVIDENCE_NOT_FOUND",
            message=f"Không tìm thấy file Parquet cho evidence '{evidence.id}'.",
            suggested_fix="Chạy Consolidator trước khi tạo biểu đồ.",
        )

    df = pd.read_parquet(pq_path)
    if df.empty:
        return ToolResult.fail(
            code="EMPTY_EVIDENCE",
            message=f"Evidence '{evidence.id}' không có dữ liệu (0 dòng) để vẽ biểu đồ.",
            suggested_fix="Kiểm tra lại câu truy vấn SQL để đảm bảo có dữ liệu trả về.",
        )

    if spec.chart_type != "histogram" and spec.y is None:
        return ToolResult.fail(
            code="INVALID_CHART_SPEC",
            message=f"Biểu đồ loại '{spec.chart_type}' bắt buộc phải chỉ định cột `y`.",
            suggested_fix="Truyền tên cột số cho `y`.",
        )

    if spec.chart_type == "combo" and (not isinstance(spec.y, str) or not spec.y2):
        return ToolResult.fail(
            code="INVALID_CHART_SPEC",
            message="Biểu đồ `combo` (2 trục Y) bắt buộc có `y` (1 cột) và `y2` (1 cột).",
            suggested_fix="Chỉ định cả `y` (cột chính) và `y2` (đường trục phụ).",
        )

    if spec.chart_type in ("pie", "heatmap") and isinstance(spec.y, list):
        return ToolResult.fail(
            code="INVALID_CHART_SPEC",
            message=f"Biểu đồ `{spec.chart_type}` chỉ hỗ trợ 1 cột `y` duy nhất.",
            suggested_fix="Truyền 1 tên cột cho `y` thay vì danh sách.",
        )

    valid_cols = [str(c) for c in df.columns]
    missing = [col for col in _collect_requested_columns(spec) if col not in valid_cols]
    if missing:
        return ToolResult.fail(
            code="INVALID_CHART_COLUMN",
            message=f"Cột {missing} không tồn tại trong evidence '{evidence.id}'.",
            suggested_fix=f"Các cột hợp lệ: {valid_cols}",
        )

    if spec.chart_type in ("line", "area", "combo"):
        df = _maybe_sort_x(df, spec.x)

    if spec.chart_type in ("bar", "pie"):
        df = _apply_top_n(df, spec)

    x_title = spec.x_label or spec.x
    y_fallback = spec.y if isinstance(spec.y, str) else "Giá trị"
    y_title = _format_axis_label(spec.y_label, y_fallback, spec.unit)
    labels: dict[str, str] = {spec.x: x_title}
    if isinstance(spec.y, str):
        labels[spec.y] = y_title
    else:
        labels["value"] = y_title
    if spec.color:
        labels[spec.color] = spec.color

    if spec.chart_type == "bar":
        if spec.orientation == "h":
            fig = px.bar(
                df,
                x=spec.y,
                y=spec.x,
                color=spec.color,
                barmode=spec.barmode,
                orientation="h",
                title=spec.title,
                labels=labels,
            )
        else:
            fig = px.bar(
                df,
                x=spec.x,
                y=spec.y,
                color=spec.color,
                barmode=spec.barmode,
                title=spec.title,
                labels=labels,
            )
    elif spec.chart_type == "line":
        fig = px.line(
            df,
            x=spec.x,
            y=spec.y,
            color=spec.color,
            markers=True,
            title=spec.title,
            labels=labels,
        )
    elif spec.chart_type == "area":
        fig = px.area(
            df,
            x=spec.x,
            y=spec.y,
            color=spec.color,
            title=spec.title,
            labels=labels,
        )
    elif spec.chart_type == "scatter":
        fig = px.scatter(
            df,
            x=spec.x,
            y=spec.y,
            color=spec.color,
            size=spec.size,
            title=spec.title,
            labels=labels,
        )
    elif spec.chart_type == "pie":
        fig = px.pie(
            df,
            names=spec.x,
            values=spec.y,
            color=spec.color,
            hole=spec.hole,
            title=spec.title,
            labels=labels,
        )
    elif spec.chart_type == "box":
        fig = px.box(
            df,
            x=spec.x,
            y=spec.y,
            color=spec.color,
            title=spec.title,
            labels=labels,
        )
    elif spec.chart_type == "histogram":
        fig = px.histogram(
            df,
            x=spec.x,
            y=spec.y,
            color=spec.color,
            title=spec.title,
            labels=labels,
        )
    elif spec.chart_type == "heatmap":
        fig = px.density_heatmap(
            df,
            x=spec.x,
            y=spec.y,
            z=spec.z,
            histfunc="avg" if spec.z else "count",
            title=spec.title,
            labels=labels,
        )
    else:  # combo
        y2_title = _format_axis_label(spec.y2_label, spec.y2 or "", spec.y2_unit)
        fig = _build_combo_figure(df, spec, x_title, y_title, y2_title)

    artifact = ChartArtifact(
        chart_id=f"chart_{spec.evidence_id}_{spec.chart_type}",
        title=spec.title,
        chart_type=spec.chart_type,
        spec=spec.model_dump(),
        plotly_json=fig.to_json(),
        evidence_id=spec.evidence_id,
    )
    return ToolResult.success(data=artifact)


class MakeChartTool(BaseTool):
    """Tool wrapper around `make_chart`."""

    name = "make_chart"
    description = (
        "Vẽ biểu đồ Plotly (bar group/stack/horizontal, line, area, scatter, "
        "pie/donut, box, histogram, heatmap, combo 2 trục Y) từ Evidence Parquet."
    )

    def run(self, spec: ChartSpec, evidence: Evidence, **_: Any) -> ToolResult:
        """Render a chart from ChartSpec and Evidence."""
        return make_chart(spec=spec, evidence=evidence)
