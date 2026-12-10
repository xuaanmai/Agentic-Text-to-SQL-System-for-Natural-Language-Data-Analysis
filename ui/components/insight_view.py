"""Streamlit component rendering structured 6-part Insight reports."""

from __future__ import annotations

import streamlit as st

from ask2insight.state import Insight


def render_insight_view(
    insight: Insight,
    extra_limitations: list[str] | None = None,
) -> None:
    """Render Headline, cited Findings, Anomalies, Hypotheses, Recommendations, and Limitations."""
    st.info(f"**Kết luận chính:** {insight.headline}")

    if insight.findings:
        st.markdown("#### Các phát hiện chính")
        for finding in insight.findings:
            badges = " ".join(
                dict.fromkeys(
                    f"`[{ref.evidence_id}]`" if ref.evidence_id else f"`[{ref.source}]`"
                    for ref in finding.refs
                )
            )
            line = f"- {finding.text}"
            if badges:
                line = f"{line} {badges}"
            st.markdown(line)

            meta_parts: list[str] = []
            if finding.derived_metric:
                meta_parts.append(f"Chỉ số dẫn xuất: {finding.derived_metric}")
            if finding.comparison:
                meta_parts.append(f"So sánh: {finding.comparison}")
            if meta_parts:
                st.caption(" • ".join(meta_parts))

    if insight.anomalies:
        anomalies_md = "\n".join(f"- {item}" for item in insight.anomalies)
        st.warning(f"**Điểm bất thường:**\n{anomalies_md}")

    if insight.hypotheses:
        hyp_md = "\n".join(f"- {item}" for item in insight.hypotheses)
        st.markdown(f"**GIẢ THUYẾT** *(cần kiểm chứng thêm)*:\n{hyp_md}")

    if insight.recommendations:
        rec_md = "\n".join(f"- {item}" for item in insight.recommendations)
        st.markdown(f"**Gợi ý hành động:**\n{rec_md}")

    all_limitations = list(dict.fromkeys([*insight.limitations, *(extra_limitations or [])]))
    if all_limitations:
        lim_md = "\n".join(f"- {item}" for item in all_limitations)
        st.markdown(f"**Giới hạn:**\n{lim_md}")
