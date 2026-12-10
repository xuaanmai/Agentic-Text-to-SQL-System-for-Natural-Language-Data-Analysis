"""Streamlit component displaying executed SQL queries, data previews, CSV download, and traces."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from ask2insight.state import FinalResponse


def render_sql_trace_view(
    response: FinalResponse,
    trace_events: list[dict[str, Any]] | None = None,
    key_prefix: str = "turn",
) -> None:
    """Render collapsible SQL queries, result DataFrames with CSV export, and trace timeline."""
    if response.sql_queries or response.tables_preview:
        with st.expander("SQL & Dữ liệu kết quả", expanded=False):
            for idx, q_item in enumerate(response.sql_queries):
                if isinstance(q_item, dict):
                    ev_id = q_item.get("evidence_id") or q_item.get("task_id") or f"sql_{idx + 1}"
                    sql_text = str(q_item.get("sql", ""))
                else:
                    ev_id = f"sql_{idx + 1}"
                    sql_text = str(q_item)
                st.caption(f"Truy vấn `{ev_id}`")
                st.code(sql_text, language="sql")

            for ev_id, rows in response.tables_preview.items():
                if not rows:
                    continue
                st.caption(f"Bảng kết quả `{ev_id}` ({len(rows)} dòng hiển thị)")
                df = pd.DataFrame(rows)
                st.dataframe(df, use_container_width=True)
                csv_bytes = df.to_csv(index=False).encode("utf-8-sig")
                st.download_button(
                    label=f"Tải CSV ({ev_id}.csv)",
                    data=csv_bytes,
                    file_name=f"{ev_id}.csv",
                    mime="text/csv",
                    key=f"{key_prefix}_dl_{ev_id}",
                )

    if trace_events:
        with st.expander(f"Trace thực thi ({len(trace_events)} bước)", expanded=False):
            total_tokens = sum(int(e.get("tokens", 0)) for e in trace_events)
            total_ms = sum(float(e.get("latency_ms", 0.0)) for e in trace_events)
            c1, c2, c3 = st.columns(3)
            c1.metric("Số bước", len(trace_events))
            c2.metric("Tổng token", total_tokens)
            c3.metric("Tổng thời gian", f"{total_ms:.0f} ms")

            timeline_rows = [
                {
                    "Bước": e.get("node", ""),
                    "Route": e.get("route", ""),
                    "Lần thử": e.get("attempt", 1),
                    "Tokens": e.get("tokens", 0),
                    "Thời gian (ms)": e.get("latency_ms", 0.0),
                    "Lý do / Ghi chú": e.get("decision_reason", ""),
                }
                for e in trace_events
            ]
            st.dataframe(pd.DataFrame(timeline_rows), use_container_width=True, hide_index=True)
