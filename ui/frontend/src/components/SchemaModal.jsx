import React, { useEffect, useState } from "react";
import { Plus, Trash2, X } from "lucide-react";

export function DataTable({ rows }) {
  if (!rows || !rows.length) {
    return <p className="dataset-meta">Không có dữ liệu.</p>;
  }
  const cols = Object.keys(rows[0]);
  return (
    <div className="table-wrap">
      <table className="data-table">
        <thead>
          <tr>
            {cols.map((c) => (
              <th key={c}>{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, idx) => (
            <tr key={idx}>
              {cols.map((c) => (
                <td key={c} title={String(row[c] ?? "")}>
                  {String(row[c] ?? "")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function SchemaModal({ dataset, onClose, onChanged, onToast }) {
  const [previews, setPreviews] = useState({});
  const [loading, setLoading] = useState(true);

  const loadPreviews = async () => {
    if (!dataset) return;
    setLoading(true);
    const map = {};
    await Promise.all(
      dataset.tables.map(async (t) => {
        const res = await fetch(
          `/api/v1/datasets/${encodeURIComponent(dataset.dataset_id)}/tables/${encodeURIComponent(
            t.table_name
          )}/preview?limit=10`
        );
        if (res.ok) {
          const data = await res.json();
          map[t.table_name] = data.preview_rows || [];
        }
      })
    );
    setPreviews(map);
    setLoading(false);
  };

  useEffect(() => {
    loadPreviews();
  }, [dataset?.dataset_id, dataset?.tables?.length]);

  if (!dataset) return null;

  const handleDeleteTable = async (tableName) => {
    await fetch(
      `/api/v1/datasets/${encodeURIComponent(dataset.dataset_id)}/tables/${encodeURIComponent(
        tableName
      )}`,
      { method: "DELETE" }
    );
    await onChanged();
    onToast(`Đã xóa bảng ${tableName}`);
  };

  const handleAddTable = async (file) => {
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch(
      `/api/v1/datasets/${encodeURIComponent(dataset.dataset_id)}/tables`,
      { method: "POST", body: fd }
    );
    if (res.ok) {
      await onChanged();
      onToast(`Đã thêm ${file.name}`);
    } else {
      const err = await res.json();
      onToast(`Lỗi: ${err.detail}`);
    }
  };

  const handleDeleteDataset = async () => {
    await fetch(`/api/v1/datasets/${encodeURIComponent(dataset.dataset_id)}`, {
      method: "DELETE",
    });
    onClose();
    await onChanged();
    onToast("Đã xóa dataset.");
  };

  return (
    <div className="modal">
      <div className="modal-backdrop" onClick={onClose} />
      <div className="modal-dialog">
        <div className="modal-header">
          <div>
            <h2>Dataset: {dataset.name}</h2>
            <p className="modal-sub">
              ID: {dataset.dataset_id} • {dataset.tables.length} bảng
            </p>
          </div>
          <button className="icon-btn" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          {loading ? (
            <div className="status-row">
              <span className="spinner" /> Đang tải preview...
            </div>
          ) : dataset.tables.length === 0 ? (
            <p className="dataset-meta">Dataset chưa có bảng nào.</p>
          ) : (
            dataset.tables.map((t) => (
              <div key={t.table_name} className="table-card">
                <div className="table-card-head">
                  <div>
                    <strong>{t.table_name}</strong>{" "}
                    <span className="dataset-meta">({t.row_count} dòng)</span>
                  </div>
                  <button
                    className="btn btn-danger btn-xs"
                    onClick={() => handleDeleteTable(t.table_name)}
                  >
                    <Trash2 size={12} /> Xóa bảng
                  </button>
                </div>
                <div className="dataset-meta" style={{ marginBottom: 8 }}>
                  {t.columns.map((c) => `${c.name} (${c.dtype})`).join(", ")}
                </div>
                <DataTable rows={previews[t.table_name] || []} />
              </div>
            ))
          )}
        </div>

        <div className="modal-footer">
          <label className="btn btn-ghost">
            <Plus size={14} /> Thêm bảng CSV
            <input
              type="file"
              accept=".csv"
              hidden
              onChange={(e) => {
                handleAddTable(e.target.files?.[0]);
                e.target.value = "";
              }}
            />
          </label>
          <button className="btn btn-danger" onClick={handleDeleteDataset}>
            <Trash2 size={14} /> Xóa Dataset
          </button>
        </div>
      </div>
    </div>
  );
}
