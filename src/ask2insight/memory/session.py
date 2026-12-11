"""In-memory and JSON-persisted session store for multi-turn conversations."""

from __future__ import annotations

import re
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from ask2insight.state import AgentState


class Turn(BaseModel):
    """A single user or assistant turn in a session conversation."""

    role: Literal["user", "assistant"]
    content: str
    route: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SessionRecord(BaseModel):
    """Persisted state and turn history for a single conversation session."""

    session_id: str
    dataset_id: str
    history: list[Turn] = Field(default_factory=list)
    last_state: AgentState | None = None
    pending_clarify: bool = False
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SessionStore:
    """Thread-safe store mapping `session_id -> SessionRecord` with JSON persistence."""

    def __init__(
        self,
        sessions_dir: Path | str = "data/memory/sessions",
        persist: bool = True,
    ) -> None:
        self.sessions_dir = Path(sessions_dir)
        self.persist = persist
        if self.persist:
            self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self._sessions: dict[str, SessionRecord] = {}
        self._lock = threading.Lock()

    def _session_path(self, session_id: str) -> Path:
        safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in session_id)
        return self.sessions_dir / f"{safe_id}.json"

    def _save_locked(self, record: SessionRecord) -> None:
        if not self.persist:
            return
        self._session_path(record.session_id).write_text(
            record.model_dump_json(indent=2),
            encoding="utf-8",
        )

    def get(self, session_id: str) -> SessionRecord | None:
        """Retrieve a session from memory or load it from disk if persisted."""
        with self._lock:
            if session_id in self._sessions:
                return self._sessions[session_id]
            if self.persist:
                path = self._session_path(session_id)
                if path.exists():
                    record = SessionRecord.model_validate_json(path.read_text(encoding="utf-8"))
                    self._sessions[session_id] = record
                    return record
            return None

    def get_or_create(self, session_id: str, dataset_id: str) -> SessionRecord:
        """Return an existing SessionRecord or create a fresh one."""
        existing = self.get(session_id)
        if existing is not None:
            return existing
        with self._lock:
            record = SessionRecord(session_id=session_id, dataset_id=dataset_id)
            self._sessions[session_id] = record
            self._save_locked(record)
            return record

    def build_agent_state(
        self,
        session_id: str,
        dataset_id: str,
        db_path: str,
        question: str,
        is_clarify_reply: bool | None = None,
    ) -> AgentState:
        """Build a new `AgentState` pre-populated with prior turns and same-dataset context."""
        record = self.get_or_create(session_id=session_id, dataset_id=dataset_id)
        if is_clarify_reply is False and record.pending_clarify:
            with self._lock:
                record.pending_clarify = False
                self._save_locked(record)

        history_dicts = [
            {"role": turn.role, "content": turn.content, "route": turn.route}
            for turn in record.history
        ]

        prior_evidences = {}
        prior_schema = None
        if record.last_state is not None and record.last_state.dataset_id == dataset_id:
            prior_evidences = dict(record.last_state.evidences)
            prior_schema = record.last_state.schema_context

        should_merge = record.pending_clarify and (is_clarify_reply is not False)
        effective_question = question
        if should_merge and record.history:
            last_user = next(
                (t.content for t in reversed(record.history) if t.role == "user"),
                None,
            )
            if last_user:
                base_question = re.sub(r"\s*\(Làm rõ:.*$", "", last_user).strip()
                trivial_greetings = {
                    "ping",
                    "hi",
                    "hello",
                    "alo",
                    "test",
                    "xin chào",
                    "chào",
                }
                if base_question and base_question.lower() not in trivial_greetings:
                    effective_question = f"{base_question} (Làm rõ: {question})"

        return AgentState(
            session_id=session_id,
            dataset_id=dataset_id,
            db_path=db_path,
            question=effective_question,
            raw_question=question,
            conversation_history=history_dicts,
            schema_context=prior_schema,
            prior_evidences=prior_evidences,
        )

    def save_turn(self, session_id: str, state: AgentState) -> SessionRecord:
        """Append the completed user/assistant turn and persist the updated session."""
        record = self.get_or_create(session_id=session_id, dataset_id=state.dataset_id)
        route = state.route_decision.route if state.route_decision else None
        user_text = state.raw_question or re.sub(r"\s*\(Làm rõ:.*$", "", state.question).strip()
        assistant_text = (
            state.final_response.answer_markdown
            if state.final_response is not None
            else (state.stop_reason or "")
        )

        with self._lock:
            was_pending_clarify = record.pending_clarify
            record.dataset_id = state.dataset_id
            record.history.append(Turn(role="user", content=user_text, route=route))
            record.history.append(Turn(role="assistant", content=assistant_text, route=route))
            record.last_state = state
            record.pending_clarify = bool(
                not was_pending_clarify
                and state.final_response is not None
                and state.final_response.route == "clarify"
            )
            record.updated_at = datetime.now(UTC)
            self._sessions[session_id] = record
            self._save_locked(record)
            return record

    def list_sessions(self) -> list[SessionRecord]:
        """List all persisted/in-memory sessions sorted by updated_at descending."""
        with self._lock:
            if self.persist:
                for path in self.sessions_dir.glob("*.json"):
                    rec = SessionRecord.model_validate_json(path.read_text(encoding="utf-8"))
                    self._sessions.setdefault(rec.session_id, rec)
            records = list(self._sessions.values())
        records.sort(key=lambda r: r.updated_at, reverse=True)
        return records

    def delete_session(self, session_id: str) -> None:
        """Remove a session from memory and disk."""
        with self._lock:
            self._sessions.pop(session_id, None)
            if self.persist:
                self._session_path(session_id).unlink(missing_ok=True)
