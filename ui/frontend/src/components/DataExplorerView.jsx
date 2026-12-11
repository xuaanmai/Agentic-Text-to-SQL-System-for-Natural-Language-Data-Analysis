import React, { useCallback, useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowUp, Database, Info, Loader2, X } from "lucide-react";

const PAGE_SIZE = 30;

function isNumericDtype(dtype) {
  const upper = String(dtype || "").toUpperCase();
  return (
    upper.includes("INT") ||
    upper.includes("DOUBLE") ||
    upper.includes("FLOAT") ||
    upper.includes("DECIMAL") ||
    upper.includes("NUMERIC") ||
    upper.includes("REAL")
  );
}

export default function DataExplorerView({ dataset }) {
  const tables = dataset?.tables || [];
  const [selectedTable, setSelectedTable] = useState(tables[0]?.table_name || "");
  const [rows, setRows] = useState([]);
  const [columns, setColumns] = useState([]);
  const [totalRows, setTotalRows] = useState(0);
  const [sortBy, setSortBy] = useState(null);
  const [sortDir, setSortDir] = useState("asc");
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");
  const [colStatsOpen, setColStatsOpen] = useState(false);
  const [colStatsLoading, setColStatsLoading] = useState(false);
  const [colStatsError, setColStatsError] = useState("");
  const [colStats, setColStats] = useState(null);
  const [activeColName, setActiveColName] = useState("");

  const scrollWrapRef = useRef(null);
  const sentinelRef = useRef(null);
  const requestSeqRef = useRef(0);

  useEffect(() => {
    const first = dataset?.tables?.[0]?.table_name || "";
    setSelectedTable(first);
    setSortBy(null);
    setSortDir("asc");
    setRows([]);
    setTotalRows(0);
    setError("");
  }, [dataset?.dataset_id]);

  const fetchBatch = useCallback(
    async ({ offset, append }) => {
      if (!dataset?.dataset_id || !selectedTable) return;
      const reqId = ++requestSeqRef.current;
      if (append) {
        setLoadingMore(true);
      } else {
        setLoading(true);
        setError("");
      }

      try {
        const params = new URLSearchParams({
          limit: String(PAGE_SIZE),
          offset: String(offset),
        });
        if (sortBy) {
          params.set("sort_by", sortBy);
          params.set("sort_dir", sortDir);
        }
        const res = await fetch(
          `/api/v1/datasets/${encodeURIComponent(dataset.dataset_id)}/tables/${encodeURIComponent(
            selectedTable
          )}/preview?${params.toString()}`
        );
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Không tải được dữ liệu bảng");
        if (reqId !== requestSeqRef.current) return;

        setColumns(data.columns || []);
        setTotalRows(data.row_count ?? 0);
        const incoming = data.preview_rows || [];
        setRows((prev) => (append ? [...prev, ...incoming] : incoming));
      } catch (err) {
        if (reqId === requestSeqRef.current) {
          setError(err.message);
        }
      } finally {
        if (reqId === requestSeqRef.current) {
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [dataset?.dataset_id, selectedTable, sortBy, sortDir]
  );

  useEffect(() => {
    if (!dataset?.dataset_id || !selectedTable) return;
    setRows([]);
    if (scrollWrapRef.current) scrollWrapRef.current.scrollTop = 0;
    fetchBatch({ offset: 0, append: false });
  }, [dataset?.dataset_id, selectedTable, sortBy, sortDir, fetchBatch]);

  const hasMore = rows.length < totalRows;

  useEffect(() => {
    const sentinel = sentinelRef.current;
    const root = scrollWrapRef.current;
    if (!sentinel || !root || !hasMore || loading || loadingMore) return;

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) {
          fetchBatch({ offset: rows.length, append: true });
        }
      },
      { root, rootMargin: "120px" }
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [hasMore, loading, loadingMore, rows.length, fetchBatch]);

  const handleSort = (colName, dir) => {
    if (sortBy === colName && sortDir === dir) {
      setSortBy(null);
      setSortDir("asc");
    } else {
      setSortBy(colName);
      setSortDir(dir);
    }
  };

  const openColumnStats = async (colName) => {
    if (!dataset?.dataset_id || !selectedTable) return;
    setActiveColName(colName);
    setColStatsOpen(true);
    setColStatsLoading(true);
    setColStatsError("");
    setColStats(null);
    try {
      const res = await fetch(
        `/api/v1/datasets/${encodeURIComponent(dataset.dataset_id)}/tables/${encodeURIComponent(
          selectedTable
        )}/columns/${encodeURIComponent(colName)}/stats`
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Không tải được thông tin cột");
      setColStats(data);
    } catch (err) {
      setColStatsError(err.message);
    } finally {
      setColStatsLoading(false);
    }
  };

  if (!dataset) {
    return (
      <div className="empty-state">
        <div className="hero-badge">Trình xem dữ liệu</div>
        <h1>Chọn hoặc tải lên một dữ liệu CSV</h1>
        <p>
          Chọn một bộ dữ liệu ở thanh dọc bên trái để xem 30 dòng đầu tiên, cuộn xuống cuối để
          tải thêm từng 30 dòng và sắp xếp tăng/giảm theo từng cột.
        </p>
      </div>
    );
  }

  return (
    <div className="explorer-container">
      <div className="explorer-toolbar">
        <div className="explorer-title-group">
          <Database size={16} />
          <strong>{dataset.name}</strong>
          {tables.length > 1 ? (
            <select
              className="select-input"
              value={selectedTable}
              onChange={(e) => {
                setSelectedTable(e.target.value);
                setSortBy(null);
              }}
            >
              {tables.map((t) => (
                <option key={t.table_name} value={t.table_name}>
                  {t.table_name} ({t.row_count.toLocaleString()} dòng)
                </option>
              ))}
            </select>
          ) : (
            <span className="pill pill-muted">{selectedTable}</span>
          )}
        </div>
        <div className="explorer-stats">
          Đang hiển thị <strong>{rows.length.toLocaleString()}</strong> /{" "}
          <strong>{totalRows.toLocaleString()}</strong> dòng
          {sortBy && (
            <span className="pill pill-accent" style={{ marginLeft: 8 }}>
              Sắp xếp: {sortBy} ({sortDir === "asc" ? "tăng dần" : "giảm dần"})
            </span>
          )}
        </div>
      </div>

      {error && <div className="callout callout-warn">Lỗi: {error}</div>}

      <div ref={scrollWrapRef} className="explorer-table-wrap">
        {loading && rows.length === 0 ? (
          <div className="explorer-loading">
            <Loader2 size={18} className="spin-icon" /> Đang tải 30 dòng đầu tiên...
          </div>
        ) : (
          <table className="data-table explorer-table">
            <thead>
              <tr>
                <th className="row-num-col">#</th>
                {columns.map((col) => {
                  const isNum = isNumericDtype(col.dtype);
                  const ascActive = sortBy === col.name && sortDir === "asc";
                  const descActive = sortBy === col.name && sortDir === "desc";
                  return (
                    <th key={col.name}>
                      <div className="th-inner">
                        <button
                          type="button"
                          className="th-col-btn"
                          title="Nhấn để xem mô tả và thống kê chi tiết cột này"
                          onClick={() => openColumnStats(col.name)}
                        >
                          <span>{col.name}</span>
                          <span className="th-type">{isNum ? "Số" : "Chữ"}</span>
                          <Info size={11} className="th-info-icon" />
                        </button>
                        <div className="sort-controls">
                          <button
                            type="button"
                            className={`sort-btn ${ascActive ? "active" : ""}`}
                            title={
                              isNum
                                ? "Sắp xếp tăng dần theo giá trị"
                                : "Sắp xếp tăng dần theo alphabet (A → Z)"
                            }
                            onClick={() => handleSort(col.name, "asc")}
                          >
                            <ArrowUp size={12} />
                          </button>
                          <button
                            type="button"
                            className={`sort-btn ${descActive ? "active" : ""}`}
                            title={
                              isNum
                                ? "Sắp xếp giảm dần theo giá trị"
                                : "Sắp xếp giảm dần theo alphabet (Z → A)"
                            }
                            onClick={() => handleSort(col.name, "desc")}
                          >
                            <ArrowDown size={12} />
                          </button>
                        </div>
                      </div>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, idx) => (
                <tr key={idx}>
                  <td className="row-num-col">{idx + 1}</td>
                  {columns.map((col) => (
                    <td key={col.name} title={String(row[col.name] ?? "")}>
                      {row[col.name] === null || row[col.name] === undefined
                        ? ""
                        : String(row[col.name])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        )}

        <div ref={sentinelRef} className="load-more-sentinel">
          {loadingMore ? (
            <span className="status-row">
              <Loader2 size={14} className="spin-icon" /> Đang tải thêm 30 dòng...
            </span>
          ) : hasMore ? (
            <span className="dataset-meta">Lướt xuống cuối để tải thêm 30 dòng...</span>
          ) : rows.length > 0 ? (
            <span className="dataset-meta">Đã hiển thị toàn bộ {rows.length.toLocaleString()} dòng.</span>
          ) : null}
        </div>
      </div>

      {colStatsOpen && (
        <div className="modal" role="dialog" aria-modal="true" aria-label="Thông tin cột">
          <div className="modal-backdrop" onClick={() => setColStatsOpen(false)} />
          <div className="modal-dialog col-stats-dialog">
            <div className="modal-header">
              <div>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <strong>{activeColName}</strong>
                  {colStats?.dtype && <span className="pill pill-accent">{colStats.dtype}</span>}
                </div>
                <div className="modal-sub">Bảng: {selectedTable}</div>
              </div>
              <button
                type="button"
                className="btn btn-ghost btn-xs"
                onClick={() => setColStatsOpen(false)}
              >
                <X size={15} />
              </button>
            </div>

            <div className="modal-body">
              {colStatsLoading ? (
                <div className="explorer-loading" style={{ padding: 28 }}>
                  <Loader2 size={18} className="spin-icon" /> Đang phân tích thông số cột...
                </div>
              ) : colStatsError ? (
                <div className="callout callout-warn">Lỗi: {colStatsError}</div>
              ) : colStats ? (
                <>
                  <div className="col-meaning-box">
                    <div className="callout-title">Ý nghĩa cột</div>
                    <div>{colStats.meaning}</div>
                  </div>

                  <div className="col-stats-grid">
                    <div className="metric-card">
                      <div className="metric-label">Kiểu dữ liệu</div>
                      <div className="metric-val metric-val-sm">{colStats.dtype}</div>
                    </div>
                    <div className="metric-card">
                      <div className="metric-label">Bản ghi không null</div>
                      <div className="metric-val metric-val-sm">
                        {colStats.non_null_count.toLocaleString()} /{" "}
                        {colStats.total_rows.toLocaleString()}
                      </div>
                    </div>
                    <div className="metric-card">
                      <div className="metric-label">Bản ghi null</div>
                      <div className="metric-val metric-val-sm">
                        {colStats.null_count.toLocaleString()}
                      </div>
                    </div>
                  </div>

                  {colStats.kind === "numeric" && colStats.numeric_stats ? (
                    <div>
                      <div className="section-header" style={{ marginBottom: 8 }}>
                        <span>Thống kê phân phối (Cột số)</span>
                      </div>
                      <div className="table-wrap">
                        <table className="data-table">
                          <thead>
                            <tr>
                              <th>Chỉ số</th>
                              <th style={{ textAlign: "right" }}>Giá trị</th>
                            </tr>
                          </thead>
                          <tbody>
                            {[
                              ["Mean (Trung bình)", colStats.numeric_stats.mean],
                              ["Min", colStats.numeric_stats.min],
                              ["Q1 (25%)", colStats.numeric_stats.q1],
                              ["Median (50%)", colStats.numeric_stats.median],
                              ["Q3 (75%)", colStats.numeric_stats.q3],
                              ["Max", colStats.numeric_stats.max],
                            ].map(([label, val]) => (
                              <tr key={label}>
                                <td>{label}</td>
                                <td style={{ textAlign: "right", fontFamily: "var(--font-mono)" }}>
                                  {val ?? "-"}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  ) : (
                    <div>
                      <div className="section-header" style={{ marginBottom: 8 }}>
                        <span>
                          Giá trị độc lập: {colStats.distinct_count.toLocaleString()} giá trị
                        </span>
                      </div>
                      <div className="table-wrap col-cat-table-wrap">
                        <table className="data-table">
                          <thead>
                            <tr>
                              <th>Giá trị</th>
                              <th style={{ textAlign: "right" }}>Số bản ghi</th>
                            </tr>
                          </thead>
                          <tbody>
                            {(colStats.value_counts || []).map((item, idx) => (
                              <tr key={idx}>
                                <td title={item.value}>{item.value}</td>
                                <td style={{ textAlign: "right" }}>
                                  {item.count.toLocaleString()}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      {colStats.distinct_count > (colStats.value_counts || []).length && (
                        <div className="dataset-meta" style={{ marginTop: 6 }}>
                          Đang hiển thị {(colStats.value_counts || []).length} giá trị phổ biến nhất
                          trên tổng số {colStats.distinct_count.toLocaleString()} giá trị độc lập.
                        </div>
                      )}
                    </div>
                  )}
                </>
              ) : null}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
