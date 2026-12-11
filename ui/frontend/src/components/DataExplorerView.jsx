import React, { useCallback, useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowUp, Database, Loader2 } from "lucide-react";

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
                        <div className="th-label">
                          <span>{col.name}</span>
                          <span className="th-type">{isNum ? "Số" : "Chữ"}</span>
                        </div>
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
    </div>
  );
}
