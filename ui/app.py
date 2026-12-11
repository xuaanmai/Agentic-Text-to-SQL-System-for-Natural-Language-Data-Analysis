"""Main Streamlit chat application for Ask2Insight."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import streamlit as st

# Ensure `ui/` is on sys.path when invoked via `streamlit run ui/app.py`
_UI_DIR = str(Path(__file__).resolve().parent)
if _UI_DIR not in sys.path:
    sys.path.insert(0, _UI_DIR)

from components.chart_view import render_chart_view
from components.data_upload_view import render_data_upload_sidebar
from components.insight_view import render_insight_view
from components.sql_trace_view import render_sql_trace_view

from ask2insight.api import _build_default_llm
from ask2insight.config import AppConfig, ArcticConfig, LLMConfig, load_config
from ask2insight.graph import Ask2InsightGraph
from ask2insight.ingestion.dataset_registry import DatasetRegistry
from ask2insight.memory.session import SessionStore
from ask2insight.models.sql_generation import ArcticClient
from ask2insight.state import FinalResponse

st.set_page_config(page_title="Ask2Insight — Agentic Data Analyst", layout="wide")


def _load_trace_events(data_dir: str, session_id: str) -> list[dict[str, Any]]:
    safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in session_id)
    trace_path = Path(data_dir) / "traces" / f"{safe_id}.jsonl"
    if not trace_path.exists():
        return []
    return [
        json.loads(line)
        for line in trace_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _render_assistant_message(
    response: FinalResponse,
    trace_events: list[dict[str, Any]] | None,
    turn_idx: int,
) -> None:
    if response.route == "clarify":
        st.warning(f"**Cần làm rõ:** {response.clarify_question or response.answer_markdown}")
        return

    if response.route == "out_of_scope":
        st.info(response.answer_markdown)
        return

    if response.insight is not None:
        tab_insight, tab_chart, tab_sql = st.tabs(
            ["Insight chính", f"Biểu đồ ({len(response.charts)})", "SQL & Trace"]
        )
        with tab_insight:
            render_insight_view(response.insight, extra_limitations=response.limitations)
        with tab_chart:
            render_chart_view(response.charts, key_prefix=f"turn_{turn_idx}")
        with tab_sql:
            render_sql_trace_view(response, trace_events=trace_events, key_prefix=f"turn_{turn_idx}")
    else:
        st.markdown(response.answer_markdown)
        if response.charts:
            render_chart_view(response.charts, key_prefix=f"turn_{turn_idx}")
        render_sql_trace_view(response, trace_events=trace_events, key_prefix=f"turn_{turn_idx}")


def main() -> None:
    st.title("Ask2Insight — Trợ lý Phân tích Dữ liệu Agentic Text-to-SQL")
    cfg: AppConfig = load_config("configs/default.yaml")
    registry = DatasetRegistry(cfg.ingestion.datasets_dir)
    sessions = SessionStore(Path(cfg.data_dir) / "memory" / "sessions")

    if "session_id" not in st.session_state:
        st.session_state["session_id"] = uuid4().hex[:12]
    if "chat_messages" not in st.session_state:
        st.session_state["chat_messages"] = []
    if "pending_clarify" not in st.session_state:
        st.session_state["pending_clarify"] = False

    with st.sidebar:
        active_dataset = render_data_upload_sidebar(registry)

        st.divider()
        st.header("3. Cấu hình Model")
        st.caption("LLM Suy luận (Router / Planner / Analyst / Verifier)")
        llm_providers = ["openai", "anthropic", "ollama", "openai_compatible"]
        llm_default_idx = (
            llm_providers.index(cfg.llm.provider)
            if cfg.llm.provider in llm_providers
            else 0
        )
        llm_provider = st.selectbox("LLM Provider", options=llm_providers, index=llm_default_idx)
        llm_model = st.text_input("LLM Model", value=cfg.llm.model)
        llm_base_url = st.text_input("LLM Base URL (tùy chọn)", value=cfg.llm.base_url or "")
        llm_api_key = st.text_input("LLM API Key (ghi đè .env)", value="", type="password")

        st.caption("Model Sinh SQL (Arctic)")
        backend_options = ["vllm", "mock", "huggingface"]
        default_idx = (
            backend_options.index(cfg.arctic.backend)
            if cfg.arctic.backend in backend_options
            else 0
        )
        arctic_backend = st.selectbox("Arctic Backend", options=backend_options, index=default_idx)
        arctic_base_url = st.text_input("Arctic Base URL", value=cfg.arctic.base_url)
        arctic_model = st.text_input("Arctic Model", value=cfg.arctic.model)
        arctic_api_key = st.text_input(
            "Arctic API Key",
            value=cfg.arctic.api_key or "",
            type="password",
        )

        if st.button("Bắt đầu phiên hội thoại mới", use_container_width=True):
            st.session_state["session_id"] = uuid4().hex[:12]
            st.session_state["chat_messages"] = []
            st.session_state["pending_clarify"] = False
            st.rerun()

    if active_dataset is None or not active_dataset.tables:
        st.info(
            "Chưa có dataset nào được nạp. Hãy **tải lên 1 hoặc nhiều file CSV** ở thanh bên trái "
            "và bấm **Nạp dữ liệu** để bắt đầu đặt câu hỏi phân tích."
        )
        return

    st.caption(
        f"Dataset đang chọn: **{active_dataset.name}** (`{active_dataset.dataset_id}`) • "
        f"Phiên: `{st.session_state['session_id']}`"
    )

    for idx, msg in enumerate(st.session_state["chat_messages"]):
        with st.chat_message(msg["role"]):
            if msg["role"] == "user":
                st.markdown(msg["content"])
            else:
                resp = FinalResponse.model_validate(msg["response"])
                _render_assistant_message(resp, msg.get("traces"), turn_idx=idx)

    placeholder = (
        "Nhập câu trả lời làm rõ cho câu hỏi trên..."
        if st.session_state["pending_clarify"]
        else "Đặt câu hỏi phân tích dữ liệu (ví dụ: Tổng doanh thu theo thành phố...)"
    )
    user_input = st.chat_input(placeholder)
    if not user_input:
        return

    st.session_state["chat_messages"].append({"role": "user", "content": user_input})
    with st.chat_message("user"):
        st.markdown(user_input)

    arctic_cfg = ArcticConfig(
        backend=arctic_backend,
        base_url=arctic_base_url,
        model=arctic_model,
        api_key=arctic_api_key.strip() or None,
        timeout_seconds=cfg.arctic.timeout_seconds,
        num_candidates=cfg.arctic.num_candidates,
        temperature=cfg.arctic.temperature,
        max_profile_chars=cfg.arctic.max_profile_chars,
    )
    runtime_cfg = cfg.model_copy(
        update={
            "llm": LLMConfig(
                provider=llm_provider,
                model=llm_model,
                base_url=llm_base_url.strip() or None,
                temperature=cfg.llm.temperature,
                max_tokens=cfg.llm.max_tokens,
            )
        }
    )
    arctic_client = ArcticClient(config=arctic_cfg, backend=arctic_backend)
    llm_client = _build_default_llm(runtime_cfg, api_key_override=llm_api_key.strip() or None)
    graph = Ask2InsightGraph(
        config=runtime_cfg, llm_client=llm_client, arctic_client=arctic_client
    )

    session_id = st.session_state["session_id"]
    db_path = str(registry.get_db_path(active_dataset.dataset_id))
    state = sessions.build_agent_state(
        session_id=session_id,
        dataset_id=active_dataset.dataset_id,
        db_path=db_path,
        question=user_input,
    )

    with st.chat_message("assistant"):
        with st.spinner("Đang phân tích dữ liệu (Router → Planner → SQL → Analyst → Verifier)..."):
            out_state = graph.run(state)
            sessions.save_turn(session_id, out_state)
            response = out_state.final_response or FinalResponse(
                route="analysis",
                answer_markdown=out_state.stop_reason or "Không có phản hồi.",
            )
            trace_events = _load_trace_events(cfg.data_dir, session_id)

        st.session_state["pending_clarify"] = response.route == "clarify"
        turn_idx = len(st.session_state["chat_messages"])
        _render_assistant_message(response, trace_events, turn_idx=turn_idx)
        st.session_state["chat_messages"].append(
            {
                "role": "assistant",
                "response": response.model_dump(mode="json"),
                "traces": trace_events,
            }
        )


if __name__ == "__main__":
    main()
