import React, { useEffect, useState } from "react";
import { Table2 } from "lucide-react";
import Sidebar from "./components/Sidebar.jsx";
import SchemaModal from "./components/SchemaModal.jsx";
import DataExplorerView from "./components/DataExplorerView.jsx";
import ChatPanel from "./components/ChatPanel.jsx";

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
  const [chatOpen, setChatOpen] = useState(false);
  const [toast, setToast] = useState("");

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

      setPendingClarify(resp.route === "clarify");
      setMessages((prev) => [...prev, { role: "assistant", response: resp }]);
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
  };

  const shellClasses = [
    "app-shell",
    sidebarCollapsed ? "sidebar-is-collapsed" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={shellClasses}>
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
          </div>
          <div className="topbar-actions">
            <button
              className="btn btn-ghost"
              disabled={!activeDataset}
              onClick={() => setShowSchema(true)}
            >
              <Table2 size={14} /> Schema
            </button>
          </div>
        </header>

        <DataExplorerView dataset={activeDataset} />
      </main>

      <ChatPanel
        open={chatOpen}
        onToggle={() => setChatOpen((prev) => !prev)}
        activeDataset={activeDataset}
        sessionId={sessionId}
        messages={messages}
        input={input}
        onInputChange={setInput}
        onSend={sendQuestion}
        onNewSession={handleNewSession}
        busy={busy}
        pendingClarify={pendingClarify}
        onCancelClarify={() => setPendingClarify(false)}
        onToast={showToast}
      />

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
