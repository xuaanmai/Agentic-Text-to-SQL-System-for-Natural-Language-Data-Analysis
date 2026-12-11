import React, { useEffect, useRef, useState } from "react";
import { MessageSquare, Send, Table2 } from "lucide-react";
import Sidebar from "./components/Sidebar.jsx";
import SchemaModal from "./components/SchemaModal.jsx";
import AssistantCard from "./components/AssistantCard.jsx";
import DataExplorerView from "./components/DataExplorerView.jsx";

const SUGGESTIONS = [
  "Tổng quan số lượng bản ghi và các chỉ số chính trong dữ liệu",
  "Lọc top 10 bản ghi có giá trị cao nhất",
  "Phân tích xu hướng, so sánh giữa các nhóm và đề xuất hành động",
  "Vẽ biểu đồ cột so sánh phân bố giữa các nhóm chính",
];

export default function App() {
  const [datasets, setDatasets] = useState([]);
  const [activeDatasetId, setActiveDatasetId] = useState(null);
  const [sessionId, setSessionId] = useState(() => crypto.randomUUID().slice(0, 12));
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [pendingClarify, setPendingClarify] = useState(false);
  const [showSchema, setShowSchema] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [activeView, setActiveView] = useState("data");
  const [toast, setToast] = useState("");
  const feedRef = useRef(null);

  const showToast = (msg) => {
    setToast(msg);
    setTimeout(() => setToast(""), 3200);
  };

  const fetchDatasets = async (preferId = null) => {
    const res = await fetch("/api/v1/datasets");
    const list = await res.json();
    setDatasets(list);
    if (preferId) {
      setActiveDatasetId(preferId);
    } else if (!activeDatasetId && list.length > 0) {
      setActiveDatasetId(list[0].dataset_id);
    } else if (activeDatasetId && !list.some((d) => d.dataset_id === activeDatasetId)) {
      setActiveDatasetId(list[0]?.dataset_id || null);
    }
  };

  useEffect(() => {
    fetchDatasets();
  }, []);

  useEffect(() => {
    if (feedRef.current) {
      feedRef.current.scrollTop = feedRef.current.scrollHeight;
    }
  }, [messages, busy]);

  const activeDataset = datasets.find((d) => d.dataset_id === activeDatasetId) || null;

  const sendQuestion = async (rawText) => {
    const q = rawText.trim();
    if (!q || busy) return;
    if (!activeDatasetId) {
      showToast("Vui lòng chọn hoặc nạp 1 dataset CSV trước.");
      return;
    }

    setInput("");
    setMessages((prev) => [...prev, { role: "user", content: q }]);
    setBusy(true);

    try {
      const endpoint = pendingClarify ? "/api/v1/clarify" : "/api/v1/query";
      const body = pendingClarify
        ? { session_id: sessionId, answer: q, dataset_id: activeDatasetId }
        : { dataset_id: activeDatasetId, session_id: sessionId, question: q };

      const res = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const resp = await res.json();
      if (!res.ok) throw new Error(resp.detail || "Lỗi xử lý truy vấn");

      let traces = [];
      try {
        const trRes = await fetch(`/api/v1/traces/${encodeURIComponent(sessionId)}`);
        if (trRes.ok) traces = (await trRes.json()).events || [];
      } catch (_) {}

      setPendingClarify(resp.route === "clarify");
      setMessages((prev) => [...prev, { role: "assistant", response: resp, traces }]);
    } catch (err) {
      setMessages((prev) => [...prev, { role: "error", content: err.message }]);
    } finally {
      setBusy(false);
    }
  };

  const handleNewSession = () => {
    setSessionId(crypto.randomUUID().slice(0, 12));
    setMessages([]);
    setPendingClarify(false);
  };

  const handleSelectDataset = (id) => {
    setActiveView("data");
    if (id === activeDatasetId) return;
    setActiveDatasetId(id);
    setSessionId(crypto.randomUUID().slice(0, 12));
    setMessages([]);
    setPendingClarify(false);
  };

  const handleUploaded = async (id) => {
    await fetchDatasets(id);
    setSessionId(crypto.randomUUID().slice(0, 12));
    setMessages([]);
    setPendingClarify(false);
    setActiveView("data");
  };

  return (
    <div className={`app-shell ${sidebarCollapsed ? "sidebar-is-collapsed" : ""}`}>
      <Sidebar
        datasets={datasets}
        activeDatasetId={activeDatasetId}
        onSelectDataset={handleSelectDataset}
        onUploaded={handleUploaded}
        onRefresh={() => fetchDatasets()}
        onToast={showToast}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((prev) => !prev)}
      />

      <main className="workspace">
        <header className="topbar">
          <div className="topbar-left">
            <span className="pill pill-accent">
              {activeDataset
                ? `${activeDataset.name} (${activeDataset.tables.length} bảng)`
                : "Chưa chọn Dataset"}
            </span>
            <div className="view-switch">
              <button
                type="button"
                className={`view-btn ${activeView === "data" ? "active" : ""}`}
                onClick={() => setActiveView("data")}
              >
                <Table2 size={14} /> Dữ liệu
              </button>
              <button
                type="button"
                className={`view-btn ${activeView === "chat" ? "active" : ""}`}
                onClick={() => setActiveView("chat")}
              >
                <MessageSquare size={14} /> Hỏi đáp AI
              </button>
            </div>
          </div>
          <div className="topbar-actions">
            <button
              className="btn btn-ghost"
              disabled={!activeDataset}
              onClick={() => setShowSchema(true)}
            >
              <Table2 size={14} /> Schema
            </button>
            {activeView === "chat" && (
              <button className="btn btn-ghost" onClick={handleNewSession}>
                Phiên mới
              </button>
            )}
          </div>
        </header>

        {activeView === "data" ? (
          <DataExplorerView dataset={activeDataset} />
        ) : (
          <>
            <div ref={feedRef} className="chat-feed">
          {messages.length === 0 ? (
            <div className="empty-state">
              <div className="hero-badge">DuckDB • Read-Only • Verifier Grounded</div>
              <h1>Hỏi đáp &amp; Phân tích dữ liệu bằng ngôn ngữ tự nhiên</h1>
              <p>
                Chọn hoặc tải lên file CSV ở thanh bên trái, sau đó đặt câu hỏi. Hệ thống sẽ tự
                động lập kế hoạch, sinh DuckDB SQL an toàn, tính toán Python, vẽ biểu đồ và kiểm
                định số liệu.
              </p>
              <div className="suggestion-grid">
                {SUGGESTIONS.map((s) => (
                  <button key={s} className="suggestion-chip" onClick={() => sendQuestion(s)}>
                    {s}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((m, idx) => {
              if (m.role === "user") {
                return (
                  <div key={idx} className="msg-user">
                    {m.content}
                  </div>
                );
              }
              if (m.role === "error") {
                return (
                  <div key={idx} className="msg-assistant">
                    <div className="callout callout-warn">Lỗi: {m.content}</div>
                  </div>
                );
              }
              return (
                <AssistantCard
                  key={idx}
                  response={m.response}
                  traces={m.traces}
                  onToast={showToast}
                />
              );
            })
          )}

          {busy && (
            <div className="msg-assistant">
              <div className="status-row">
                <span className="spinner" /> Đang phân tích dữ liệu (Router → Planner → SQL →
                Analyst → Verifier)...
              </div>
            </div>
          )}
        </div>

        <form
          className="chat-input-bar"
          onSubmit={(e) => {
            e.preventDefault();
            sendQuestion(input);
          }}
        >
          {pendingClarify && (
            <div className="clarify-banner">
              <span>Hệ thống đang chờ bạn trả lời làm rõ câu hỏi trước đó</span>
              <button
                type="button"
                className="btn-link"
                onClick={() => setPendingClarify(false)}
              >
                Hủy
              </button>
            </div>
          )}
          <div className="input-row">
            <textarea
              className="question-input"
              rows={1}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  sendQuestion(input);
                }
              }}
              placeholder="Đặt câu hỏi phân tích dữ liệu (Enter để gửi, Shift+Enter xuống dòng)..."
            />
            <button type="submit" className="btn btn-primary send-btn" disabled={busy}>
              <Send size={14} /> Gửi
            </button>
          </div>
        </form>
          </>
        )}
      </main>

      {showSchema && (
        <SchemaModal
          dataset={activeDataset}
          onClose={() => setShowSchema(false)}
          onChanged={() => fetchDatasets()}
          onToast={showToast}
        />
      )}

      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}
