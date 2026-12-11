import React, { useRef, useState } from "react";
import {
  Activity,
  Database,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  UploadCloud,
} from "lucide-react";

export default function Sidebar({
  datasets,
  activeDatasetId,
  onSelectDataset,
  onUploaded,
  onRefresh,
  onToast,
  collapsed,
  onToggleCollapse,
}) {
  const [datasetName, setDatasetName] = useState("My Dataset");
  const [selectedFiles, setSelectedFiles] = useState([]);
  const [uploading, setUploading] = useState(false);
  const [dragover, setDragover] = useState(false);
  const [pinging, setPinging] = useState(false);
  const [pingData, setPingData] = useState(null);
  const fileRef = useRef(null);

  const handleUpload = async () => {
    if (!selectedFiles.length) {
      onToast("Vui lòng chọn ít nhất 1 file CSV.");
      return;
    }
    const fd = new FormData();
    fd.append("name", datasetName.trim() || "Dataset");
    selectedFiles.forEach((f) => fd.append("files", f));
    setUploading(true);
    try {
      const res = await fetch("/api/v1/datasets/upload", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Lỗi nạp CSV");
      setSelectedFiles([]);
      if (fileRef.current) fileRef.current.value = "";
      await onUploaded(data.dataset_id);
      onToast(`Đã nạp dataset "${data.name}" thành công!`);
    } catch (err) {
      onToast(`Lỗi: ${err.message}`);
    } finally {
      setUploading(false);
    }
  };

  const handlePing = async () => {
    setPinging(true);
    try {
      const res = await fetch("/api/v1/models/ping", { method: "POST" });
      const data = await res.json();
      setPingData(data);
    } catch (err) {
      setPingData({ error: err.message });
    } finally {
      setPinging(false);
    }
  };

  if (collapsed) {
    return (
      <aside className="sidebar sidebar-collapsed">
        <button
          type="button"
          className="btn btn-ghost btn-xs collapse-btn"
          title="Mở rộng thanh dữ liệu"
          onClick={onToggleCollapse}
        >
          <PanelLeftOpen size={16} />
        </button>
        <div className="collapsed-list">
          {datasets.map((d) => (
            <button
              key={d.dataset_id}
              type="button"
              className={`collapsed-item ${d.dataset_id === activeDatasetId ? "active" : ""}`}
              title={d.tables.map((t) => t.table_name).join(", ") || d.name}
              onClick={() => onSelectDataset(d.dataset_id)}
            >
              <Database size={15} />
            </button>
          ))}
        </div>
      </aside>
    );
  }

  return (
    <aside className="sidebar">
      <div className="brand">
        <div className="brand-logo">A2I</div>
        <div style={{ flex: 1 }}>
          <div className="brand-title">Ask2Insight</div>
          <div className="brand-sub">Agentic Text-to-SQL</div>
        </div>
        <button
          type="button"
          className="btn btn-ghost btn-xs collapse-btn"
          title="Thu gọn thanh bên trái"
          onClick={onToggleCollapse}
        >
          <PanelLeftClose size={16} />
        </button>
      </div>

      <section className="sidebar-card">
        <div className="section-header">
          <span>Nạp dữ liệu CSV</span>
        </div>
        <input
          type="text"
          className="text-input"
          value={datasetName}
          onChange={(e) => setDatasetName(e.target.value)}
          placeholder="Tên dataset..."
        />
        <label
          className={`drop-zone ${dragover ? "dragover" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragover(true);
          }}
          onDragLeave={() => setDragover(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragover(false);
            const files = Array.from(e.dataTransfer.files).filter((f) =>
              f.name.toLowerCase().endsWith(".csv")
            );
            if (files.length) setSelectedFiles(files);
          }}
        >
          <input
            ref={fileRef}
            type="file"
            accept=".csv"
            multiple
            hidden
            onChange={(e) => setSelectedFiles(Array.from(e.target.files || []))}
          />
          <UploadCloud size={20} color="#6366f1" />
          <div className="drop-text">
            Chọn hoặc kéo thả file <strong>.csv</strong>
          </div>
          <div className="drop-sub">
            {selectedFiles.length
              ? selectedFiles.map((f) => f.name).join(", ")
              : "Hỗ trợ nhiều file cùng lúc"}
          </div>
        </label>
        <button
          className="btn btn-primary full-width"
          onClick={handleUpload}
          disabled={uploading}
        >
          {uploading ? <span className="spinner" /> : null}
          {uploading ? "Đang nạp..." : "Nạp vào DuckDB"}
        </button>
      </section>

      <section className="sidebar-section">
        <div className="section-header">
          <span>
            <Database size={12} style={{ marginRight: 5, verticalAlign: "middle" }} />
            Datasets
          </span>
          <button className="icon-btn" onClick={onRefresh} title="Làm mới">
            <RefreshCw size={13} />
          </button>
        </div>
        <div className="datasets-list">
          {datasets.length === 0 ? (
            <div className="dataset-meta">Chưa có dataset nào. Hãy nạp CSV ở trên.</div>
          ) : (
            datasets.map((d) => {
              const totalRows = d.tables.reduce((acc, t) => acc + (t.row_count || 0), 0);
              const tableNames = d.tables.map((t) => t.table_name).join(", ");
              return (
                <div
                  key={d.dataset_id}
                  className={`dataset-item ${
                    d.dataset_id === activeDatasetId ? "active" : ""
                  }`}
                  onClick={() => onSelectDataset(d.dataset_id)}
                >
                  <div className="dataset-name">{d.name}</div>
                  {tableNames && (
                    <div className="dataset-meta" style={{ wordBreak: "break-all" }}>
                      {tableNames}
                    </div>
                  )}
                  <div className="dataset-meta">
                    {d.tables.length} bảng • {totalRows.toLocaleString()} dòng
                  </div>
                </div>
              );
            })
          )}
        </div>
      </section>

      <section className="sidebar-card">
        <div className="section-header">
          <span>
            <Activity size={12} style={{ marginRight: 5, verticalAlign: "middle" }} />
            Trạng thái Model
          </span>
          <button className="btn btn-ghost btn-xs" onClick={handlePing} disabled={pinging}>
            {pinging ? "..." : "Ping"}
          </button>
        </div>
        <div className="model-status">
          {!pingData ? (
            <div className="status-row">
              <span className="dot dot-idle" /> Bấm Ping để kiểm tra API
            </div>
          ) : pingData.error ? (
            <div className="status-row">
              <span className="dot dot-err" /> {pingData.error}
            </div>
          ) : (
            <>
              <div className="status-row">
                <span className={`dot ${pingData.llm.ok ? "dot-ok" : "dot-err"}`} />
                <div>
                  <strong>LLM:</strong> {pingData.llm.model}{" "}
                  {pingData.llm.ok
                    ? `(${pingData.llm.latency_ms}ms)`
                    : `— ${pingData.llm.error}`}
                </div>
              </div>
              <div className="status-row">
                <span className={`dot ${pingData.sql_model.ok ? "dot-ok" : "dot-err"}`} />
                <div>
                  <strong>SQL:</strong> {pingData.sql_model.model}{" "}
                  {pingData.sql_model.ok
                    ? `(${pingData.sql_model.latency_ms}ms)`
                    : `— ${pingData.sql_model.error}`}
                </div>
              </div>
            </>
          )}
        </div>
      </section>
    </aside>
  );
}
