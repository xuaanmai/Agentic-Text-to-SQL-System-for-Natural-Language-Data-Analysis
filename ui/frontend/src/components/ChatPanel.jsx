import React, { useEffect, useRef } from "react";
import { Bot, RotateCcw, Send, X } from "lucide-react";
import AssistantCard from "./AssistantCard.jsx";

const SUGGESTIONS = [
  "Tổng quan số lượng bản ghi và các chỉ số chính trong dữ liệu",
  "Dữ liệu có những cột nào, ý nghĩa từng cột là gì?",
  "Phân tích xu hướng, so sánh giữa các nhóm và đề xuất hành động",
  "Vẽ biểu đồ cột so sánh phân bố giữa các nhóm chính",
];

export default function ChatPanel({
  open,
  onToggle,
  activeDataset,
  sessionId,
  messages,
  input,
  onInputChange,
  onSend,
  onNewSession,
  busy,
  pendingClarify,
  onCancelClarify,
  onToast,
}) {
  const feedRef = useRef(null);

  useEffect(() => {
    if (open && feedRef.current) {
      feedRef.current.scrollTop = feedRef.current.scrollHeight;
    }
  }, [open, messages, busy]);

  return (
    <>
      {open && (
        <section className="chat-popup" aria-label="Hỏi đáp với AI">
          <div className="chat-panel-header">
            <div className="chat-panel-title">
              <Bot size={16} />
              <span>Hỏi đáp với AI</span>
            </div>
            <div className="chat-panel-actions">
              <button
                type="button"
                className="btn btn-ghost btn-xs"
                title="Phiên hội thoại mới"
                onClick={onNewSession}
              >
                <RotateCcw size={12} /> Phiên mới
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-xs"
                title="Đóng cửa sổ chat"
                onClick={onToggle}
              >
                <X size={15} />
              </button>
            </div>
          </div>

          <div ref={feedRef} className="chat-feed chat-panel-feed">
            {messages.length === 0 ? (
              <div className="chat-empty">
                <p>
                  Đặt câu hỏi về <strong>{activeDataset?.name || "dữ liệu hiện tại"}</strong> để tự
                  động sinh SQL, phân tích số liệu và vẽ biểu đồ.
                </p>
                <div className="chat-suggestions">
                  {SUGGESTIONS.map((s) => (
                    <button
                      key={s}
                      type="button"
                      className="suggestion-chip"
                      onClick={() => onSend(s)}
                    >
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
                return <AssistantCard key={idx} response={m.response} onToast={onToast} />;
              })
            )}

            {busy && (
              <div className="msg-assistant">
                <div className="status-row">
                  <span className="spinner" /> Đang phân tích dữ liệu...
                </div>
              </div>
            )}
          </div>

          <form
            className="chat-input-bar chat-panel-input-bar"
            onSubmit={(e) => {
              e.preventDefault();
              onSend(input);
            }}
          >
            {pendingClarify && (
              <div className="clarify-banner">
                <span>Đang chờ trả lời làm rõ</span>
                <button type="button" className="btn-link" onClick={onCancelClarify}>
                  Hủy
                </button>
              </div>
            )}
            <div className="input-row">
              <textarea
                className="question-input"
                rows={1}
                value={input}
                onChange={(e) => onInputChange(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    onSend(input);
                  }
                }}
                placeholder="Hỏi AI về dữ liệu..."
              />
              <button type="submit" className="btn btn-primary send-btn" disabled={busy} title="Gửi">
                <Send size={14} />
              </button>
            </div>
            <div className="chat-session-hint">Phiên: {sessionId}</div>
          </form>
        </section>
      )}

      <button
        type="button"
        className={`chatbot-fab ${open ? "active" : ""}`}
        title={open ? "Thu gọn Hỏi đáp với AI" : "Mở Hỏi đáp với AI"}
        onClick={onToggle}
      >
        {open ? <X size={20} /> : <Bot size={22} />}
      </button>
    </>
  );
}
