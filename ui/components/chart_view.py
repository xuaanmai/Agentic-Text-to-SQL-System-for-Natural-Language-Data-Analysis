"""Streamlit component rendering Plotly ChartArtifact objects."""

from __future__ import annotations

import plotly.io as pio
import streamlit as st

from ask2insight.state import ChartArtifact


def render_chart_view(charts: list[ChartArtifact], key_prefix: str = "chart") -> None:
    """Deserialize each ChartArtifact's Plotly JSON and display it interactively."""
    if not charts:
        st.caption("Không có biểu đồ nào được tạo cho câu hỏi này.")
        return

    for idx, chart in enumerate(charts):
        if not chart.plotly_json:
            continue
        fig = pio.from_json(chart.plotly_json)
        st.plotly_chart(fig, use_container_width=True, key=f"{key_prefix}_{idx}_{chart.chart_id}")
