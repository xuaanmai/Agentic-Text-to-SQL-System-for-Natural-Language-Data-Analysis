"""Minimal Streamlit UI for uploading CSV datasets and testing Text-to-SQL."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from ask2insight.agents.schema_grounding import run_schema_grounding
from ask2insight.config import AppConfig, ArcticConfig, load_config
from ask2insight.exceptions import Ask2InsightError
from ask2insight.graph import Ask2InsightGraph
from ask2insight.ingestion.dataset_registry import DatasetRegistry
from ask2insight.models.sql_generation import ArcticClient
from ask2insight.state import AgentState
from ask2insight.tools.sql_generate import generate_and_select_best_sql

st.set_page_config(page_title="Ask2Insight - Text2SQL Test UI", layout="wide")


def _get_config() -> AppConfig:
    return load_config("configs/default.yaml")


def main() -> None:
    st.title("Ask2Insight — Text-to-SQL Test UI")
    cfg = _get_config()
    registry = DatasetRegistry(cfg.ingestion.datasets_dir)

    with st.sidebar:
        st.header("1. Nạp dữ liệu CSV")
        dataset_name = st.text_input("Tên dataset mới", value="Demo Dataset")
        uploaded_files = st.file_uploader(
            "Chọn 1 hoặc nhiều file CSV",
            type=["csv"],
            accept_multiple_files=True,
        )
        if st.button("Nạp CSV vào DuckDB", type="primary", use_container_width=True):
            if not uploaded_files:
                st.warning("Vui lòng chọn ít nhất 1 file CSV.")
            else:
                try:
                    csv_payload = [(f.name, f.getvalue()) for f in uploaded_files]
                    meta = registry.create_dataset(name=dataset_name or "Dataset", csv_files=csv_payload)
                    st.session_state["active_dataset_id"] = meta.dataset_id
                    st.success(f"Đã tạo dataset `{meta.name}` ({len(meta.tables)} bảng).")
                    st.rerun()
                except Ask2InsightError as exc:
                    st.error(f"Lỗi nạp CSV: {exc}")

        st.divider()
        st.header("2. Chọn Dataset")
        datasets = registry.list_datasets()
        if not datasets:
            st.info("Chưa có dataset nào. Hãy upload file CSV ở trên.")
            active_dataset = None
        else:
            dataset_map = {d.dataset_id: d for d in datasets}
            ids = list(dataset_map.keys())
            default_id = st.session_state.get("active_dataset_id")
            default_idx = ids.index(default_id) if default_id in ids else 0
            selected_id = st.selectbox(
                "Dataset hiện có",
                options=ids,
                index=default_idx,
                format_func=lambda did: f"{dataset_map[did].name} ({did})",
            )
            st.session_state["active_dataset_id"] = selected_id
            active_dataset = dataset_map[selected_id]

            extra_csv = st.file_uploader(
                "Thêm bảng CSV vào dataset này",
                type=["csv"],
                key="add_csv_uploader",
            )
            if extra_csv is not None and st.button("Thêm bảng", use_container_width=True):
                try:
                    registry.add_csv_to_dataset(
                        selected_id,
                        extra_csv.name,
                        extra_csv.getvalue(),
                    )
                    st.success(f"Đã thêm `{extra_csv.name}`.")
                    st.rerun()
                except Ask2InsightError as exc:
                    st.error(f"Lỗi thêm CSV: {exc}")

            if st.button("Xóa dataset đang chọn", use_container_width=True):
                registry.delete_dataset(selected_id)
                st.session_state.pop("active_dataset_id", None)
                st.rerun()

        st.divider()
        st.header("3. Cấu hình Arctic Text2SQL")
        backend_options = ["vllm", "mock", "huggingface"]
        default_backend_idx = (
            backend_options.index(cfg.arctic.backend)
            if cfg.arctic.backend in backend_options
            else 0
        )
        arctic_backend = st.selectbox("Backend", options=backend_options, index=default_backend_idx)
        arctic_base_url = st.text_input("Base URL (vLLM / API)", value=cfg.arctic.base_url)
        arctic_model = st.text_input("Model", value=cfg.arctic.model)
        arctic_api_key = st.text_input(
            "API Key (ARCTIC_API_KEY)",
            value=cfg.arctic.api_key or "",
            type="password",
        )

        mock_sql = ""
        if arctic_backend == "mock":
            first_tbl = active_dataset.tables[0].table_name if active_dataset and active_dataset.tables else "table"
            mock_sql = st.text_area(
                "Mock SQL trả về (để test UI không cần GPU)",
                value=f'SELECT * FROM "{first_tbl}" LIMIT 10',
                height=90,
            )

    if active_dataset is None:
        st.info("Hãy upload ít nhất 1 file CSV ở thanh bên trái để bắt đầu truy vấn.")
        return

    with st.expander(
        f"Schema dataset: {active_dataset.name} ({len(active_dataset.tables)} bảng)",
        expanded=True,
    ):
        for tbl in active_dataset.tables:
            cols_str = ", ".join(f"{c.name} ({c.dtype})" for c in tbl.columns)
            st.markdown(f"- **`{tbl.table_name}`** ({tbl.row_count} dòng): `{cols_str}`")
            preview = registry.get_table_preview(
                active_dataset.dataset_id,
                tbl.table_name,
                limit=5,
            )
            if preview:
                st.dataframe(pd.DataFrame(preview), use_container_width=True)

    st.subheader("Đặt câu hỏi & Sinh SQL")
    question = st.text_area(
        "Câu hỏi ngôn ngữ tự nhiên",
        placeholder="Ví dụ: Tổng doanh thu theo từng thành phố là bao nhiêu?",
        height=100,
    )
    mode = st.radio(
        "Chế độ sinh SQL",
        options=["Single-shot (run_sql_only)", "Best-of-N Voting"],
        horizontal=True,
    )

    if st.button("Sinh & Thực thi SQL", type="primary"):
        if not question.strip():
            st.warning("Vui lòng nhập câu hỏi.")
            return

        arctic_cfg = ArcticConfig(
            backend=arctic_backend,
            base_url=arctic_base_url,
            model=arctic_model,
            api_key=arctic_api_key.strip() or None,
            timeout_seconds=cfg.arctic.timeout_seconds,
            num_candidates=cfg.arctic.num_candidates,
            temperature=cfg.arctic.temperature,
        )
        mock_payload = [mock_sql] if arctic_backend == "mock" and mock_sql.strip() else None
        arctic_client = ArcticClient(
            config=arctic_cfg,
            backend=arctic_backend,
            mock_responses=mock_payload,
        )

        db_path = str(registry.get_db_path(active_dataset.dataset_id))
        state = AgentState(
            dataset_id=active_dataset.dataset_id,
            db_path=db_path,
            question=question.strip(),
        )

        with st.spinner("Đang ground schema, sinh SQL và thực thi trên DuckDB..."):
            if mode == "Single-shot (run_sql_only)":
                out = Ask2InsightGraph(config=cfg, arctic_client=arctic_client).run_sql_only(state)
                if out.stop_reason:
                    st.error(f"Lỗi: {out.stop_reason}")
                if out.final_response and out.final_response.sql_queries:
                    sql_text = out.final_response.sql_queries[0]["sql"]
                    st.markdown("**SQL đã sinh & kiểm chứng:**")
                    st.code(sql_text, language="sql")
                    rows = out.final_response.tables_preview.get("ev_sql_1", [])
                    st.markdown(f"**Kết quả ({len(rows)} dòng preview):**")
                    st.dataframe(pd.DataFrame(rows), use_container_width=True)
            else:
                state = run_schema_grounding(state, cfg)
                assert state.schema_ctx is not None
                res = generate_and_select_best_sql(
                    arctic=arctic_client,
                    db_path=db_path,
                    question=state.question,
                    schema_ctx=state.schema_ctx,
                    timeout_s=float(cfg.limits.query_timeout_seconds),
                    max_result_rows=cfg.limits.max_result_rows,
                )
                if not res.ok:
                    st.error(res.error.message if res.error else "Thất bại")
                else:
                    st.success(
                        f"Đạt {res.data['valid_candidates']}/{res.data['total_candidates']} "
                        f"ứng viên hợp lệ • Nhóm thắng: {res.data['votes']} phiếu • "
                        f"{res.data['elapsed_ms']:.1f} ms"
                    )
                    st.markdown("**SQL chiến thắng:**")
                    st.code(res.data["sql"], language="sql")
                    st.dataframe(res.data["exec_data"]["df"], use_container_width=True)


if __name__ == "__main__":
    main()
