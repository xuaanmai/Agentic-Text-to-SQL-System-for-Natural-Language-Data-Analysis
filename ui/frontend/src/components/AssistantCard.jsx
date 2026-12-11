import React, { useEffect, useRef, useState } from "react";
import Plotly from "plotly.js-dist-min";
import { ChevronDown, ChevronRight, Code2, Copy, Download } from "lucide-react";
import { DataTable } from "./SchemaModal.jsx";

function PlotlyChart({ plotlyJson }) {
  const ref = useRef(null);

  useEffect(() => {
    if (!ref.current || !plotlyJson) return;
    const fig = JSON.parse(plotlyJson);
    const layout = {
      ...fig.layout,
      paper_bgcolor: "rgba(0,0,0,0)",
      plot_bgcolor: "rgba(23,30,46,0.6)",
      font: { color: "#e6ecf5", family: "Inter, sans-serif" },
    };
    Plotly.newPlot(ref.current, fig.data, layout, { responsive: true });
    return () => {
      if (ref.current) Plotly.purge(ref.current);
    };
  }, [plotlyJson]);

  return <div ref={ref} className="chart-box" />;
}

function downloadCSV(rows, filename) {
  if (!rows || !rows.length) return;
  const cols = Object.keys(rows[0]);
  const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const lines = [cols.map(esc).join(","), ...rows.map((r) => cols.map((c) => esc(r[c])).join(","))];
  const blob = new Blob(["\uFEFF" + lines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export default function AssistantCard({ response, onToast }) {
  const [showMore, setShowMore] = useState(false);

  const charts = response.charts || [];
  const sqlQueries = response.sql_queries || [];
  const previews = response.tables_preview || {};
  const previewEntries = Object.entries(previews);
  const ins = response.insight;
  const allLimitations = [
    ...new Set([...(ins?.limitations || []), ...(response.limitations || [])]),
  ];

  const hasExtraDetails = sqlQueries.length > 0 || (response.route !== "sql_only" && previewEntries.length > 0);

  return (
    <div className="msg-assistant">
      {response.route === "clarify" ? (
        <div className="answer-text">{response.clarify_question || response.answer_markdown}</div>
      ) : response.route === "out_of_scope" ? (
        <div className="answer-text">{response.answer_markdown}</div>
      ) : response.route === "sql_only" ? (
        <div>
          {previewEntries.length > 0 ? (
            previewEntries.map(([eid, rows]) => (
              <div key={eid} style={{ marginBottom: 8 }}>
                <div className="table-toolbar">
                  <span className="dataset-meta">Kết quả ({rows.length} dòng)</span>
                  <button
                    className="btn btn-ghost btn-xs"
                    onClick={() => downloadCSV(rows, `${eid}.csv`)}
                  >
                    <Download size={11} /> Tải CSV
                  </button>
                </div>
                <DataTable rows={rows} />
              </div>
            ))
          ) : (
            <div className="answer-text">{response.answer_markdown}</div>
          )}
        </div>
      ) : response.route === "chart_only" ? (
        <div>
          {charts.length > 0 ? (
            charts.map((c, idx) => <PlotlyChart key={idx} plotlyJson={c.plotly_json} />)
          ) : (
            <div className="answer-text">{response.answer_markdown}</div>
          )}
        </div>
      ) : !ins ? (
        <div>
          <div className="answer-text">{response.answer_markdown}</div>
          {charts.length > 0 && (
            <div style={{ marginTop: 12 }}>
              {charts.map((c, idx) => (
                <PlotlyChart key={idx} plotlyJson={c.plotly_json} />
              ))}
            </div>
          )}
        </div>
      ) : (
        <div>
          <div className="headline-box">{ins.headline}</div>
          {ins.findings?.length > 0 && (
            <ul className="insight-list">
              {ins.findings.map((f, i) => (
                <li key={i} className="finding-item">
                  {f.text}
                </li>
              ))}
            </ul>
          )}
          {ins.anomalies?.length > 0 && (
            <div className="callout callout-warn">
              <div className="callout-title">Điểm bất thường</div>
              <ul>
                {ins.anomalies.map((a, i) => (
                  <li key={i}>{a}</li>
                ))}
              </ul>
            </div>
          )}
          {ins.hypotheses?.length > 0 && (
            <div className="callout callout-hyp">
              <div className="callout-title">Giả thuyết</div>
              <ul>
                {ins.hypotheses.map((h, i) => (
                  <li key={i}>{h}</li>
                ))}
              </ul>
            </div>
          )}
          {ins.recommendations?.length > 0 && (
            <div className="callout callout-rec">
              <div className="callout-title">Gợi ý</div>
              <ul>
                {ins.recommendations.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
            </div>
          )}
          {charts.length > 0 && (
            <div style={{ marginTop: 12 }}>
              {charts.map((c, idx) => (
                <PlotlyChart key={idx} plotlyJson={c.plotly_json} />
              ))}
            </div>
          )}
        </div>
      )}

      {allLimitations.length > 0 && (
        <div className="callout callout-lim">
          <div className="callout-title">Lưu ý</div>
          <ul>
            {allLimitations.map((l, i) => (
              <li key={i}>{l}</li>
            ))}
          </ul>
        </div>
      )}

      {hasExtraDetails && (
        <div className="more-section">
          <button
            type="button"
            className="more-toggle"
            onClick={() => setShowMore((prev) => !prev)}
          >
            {showMore ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            <Code2 size={13} />
            <span>
              Xem thêm
              {sqlQueries.length > 0 ? ` (${sqlQueries.length} câu lệnh SQL)` : ""}
            </span>
          </button>

          {showMore && (
            <div className="more-body">
              {sqlQueries.map((q, idx) => {
                const sqlStr = typeof q === "string" ? q : q.sql || "";
                const label =
                  typeof q === "string" ? `SQL #${idx + 1}` : `SQL ${q.evidence_id || q.task_id}`;
                return (
                  <div key={idx} className="sql-block">
                    <div className="sql-header">
                      <span>{label}</span>
                      <button
                        className="btn btn-ghost btn-xs"
                        onClick={async () => {
                          await navigator.clipboard.writeText(sqlStr);
                          onToast("Đã sao chép SQL!");
                        }}
                      >
                        <Copy size={11} /> Copy SQL
                      </button>
                    </div>
                    <pre className="sql-code">{sqlStr}</pre>
                  </div>
                );
              })}

              {response.route !== "sql_only" &&
                previewEntries.map(([eid, rows]) => (
                  <div key={eid} style={{ marginTop: 10 }}>
                    <div className="table-toolbar">
                      <span className="dataset-meta">
                        Dữ liệu {eid} ({rows.length} dòng)
                      </span>
                      <button
                        className="btn btn-ghost btn-xs"
                        onClick={() => downloadCSV(rows, `${eid}.csv`)}
                      >
                        <Download size={11} /> Tải CSV
                      </button>
                    </div>
                    <DataTable rows={rows} />
                  </div>
                ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
