"""Sidebar component for uploading CSV files, editing table names, and inspecting datasets."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from ask2insight.exceptions import Ask2InsightError
from ask2insight.ingestion.csv_loader import sanitize_identifier
from ask2insight.ingestion.dataset_registry import DatasetMetadata, DatasetRegistry


def render_data_upload_sidebar(registry: DatasetRegistry) -> DatasetMetadata | None:
    """Render dataset upload, table-name editing, dataset selector, preview, and delete controls."""
    st.header("1. Nạp dữ liệu CSV")
    dataset_name = st.text_input("Tên dataset mới", value="Dataset Mới", key="new_dataset_name")
    uploaded_files = st.file_uploader(
        "Chọn một hoặc nhiều file CSV",
        type=["csv"],
        accept_multiple_files=True,
        key="create_csv_uploader",
    )

    edited_names: dict[str, str] = {}
    if uploaded_files:
        st.caption("Xem / chỉnh sửa tên bảng trước khi nạp:")
        name_rows = [
            {
                "File gốc": f.name,
                "Tên bảng": sanitize_identifier(f.name),
            }
            for f in uploaded_files
        ]
        edited_df = st.data_editor(
            pd.DataFrame(name_rows),
            disabled=["File gốc"],
            hide_index=True,
            use_container_width=True,
            key="csv_table_name_editor",
        )
        for _, row in edited_df.iterrows():
            edited_names[str(row["File gốc"])] = str(row["Tên bảng"]).strip()

    if st.button("Nạp dữ liệu", type="primary", use_container_width=True):
        if not uploaded_files:
            st.warning("Vui lòng chọn ít nhất 1 file CSV.")
        else:
            try:
                csv_payload: list[tuple[str, bytes]] = []
                for f in uploaded_files:
                    custom_tbl = edited_names.get(f.name, "").strip()
                    effective_name = f"{custom_tbl}.csv" if custom_tbl else f.name
                    csv_payload.append((effective_name, f.getvalue()))

                meta = registry.create_dataset(
                    name=dataset_name.strip() or "Dataset",
                    csv_files=csv_payload,
                )
                st.session_state["active_dataset_id"] = meta.dataset_id
                st.success(f"Đã nạp dataset `{meta.name}` ({len(meta.tables)} bảng).")
                st.rerun()
            except Ask2InsightError as exc:
                st.error(f"Lỗi nạp CSV: {exc}")

    st.divider()
    st.header("2. Chọn Dataset đang dùng")
    datasets = registry.list_datasets()
    if not datasets:
        st.info("Chưa có dataset nào.")
        return None

    dataset_map = {d.dataset_id: d for d in datasets}
    ids = list(dataset_map.keys())
    current_id = st.session_state.get("active_dataset_id")
    default_idx = ids.index(current_id) if current_id in ids else 0

    selected_id = st.selectbox(
        "Dataset hoạt động",
        options=ids,
        index=default_idx,
        format_func=lambda did: f"{dataset_map[did].name} ({len(dataset_map[did].tables)} bảng)",
        key="dataset_selector",
    )
    st.session_state["active_dataset_id"] = selected_id
    active = dataset_map[selected_id]

    with st.expander(f"Schema & 10 dòng đầu ({len(active.tables)} bảng)", expanded=False):
        for tbl in active.tables:
            col_list = ", ".join(f"{c.name} ({c.dtype})" for c in tbl.columns)
            st.markdown(f"**`{tbl.table_name}`** — {tbl.row_count} dòng")
            st.caption(col_list)
            preview = registry.get_table_preview(active.dataset_id, tbl.table_name, limit=10)
            if preview:
                st.dataframe(pd.DataFrame(preview), use_container_width=True, height=180)
            if st.button(
                f"Xóa bảng `{tbl.table_name}`",
                key=f"del_tbl_{active.dataset_id}_{tbl.table_name}",
                use_container_width=True,
            ):
                try:
                    registry.delete_table(active.dataset_id, tbl.table_name)
                    st.rerun()
                except Ask2InsightError as exc:
                    st.error(str(exc))
            st.divider()

    extra_csv = st.file_uploader(
        "Thêm file CSV vào dataset này",
        type=["csv"],
        key="add_extra_csv",
    )
    if extra_csv is not None:
        custom_extra = st.text_input(
            "Tên bảng cho file thêm",
            value=sanitize_identifier(extra_csv.name),
            key="extra_table_name",
        )
        if st.button("Thêm bảng vào dataset", use_container_width=True):
            try:
                registry.add_csv_to_dataset(
                    dataset_id=active.dataset_id,
                    filename=extra_csv.name,
                    content=extra_csv.getvalue(),
                    table_name=custom_extra.strip() or None,
                )
                st.success(f"Đã thêm bảng từ `{extra_csv.name}`.")
                st.rerun()
            except Ask2InsightError as exc:
                st.error(str(exc))

    if st.button("Xóa dataset đang chọn", use_container_width=True):
        registry.delete_dataset(active.dataset_id)
        st.session_state.pop("active_dataset_id", None)
        st.rerun()

    return active
