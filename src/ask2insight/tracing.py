"""Structured JSONL execution tracer with pluggable observability hooks."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel


class TraceEvent(BaseModel):
    """Single node execution trace record persisted to JSONL."""

    timestamp: str
    session_id: str
    node: str
    route: str | None = None
    attempt: int = 1
    input_summary: Any = ""
    output_summary: Any = ""
    decision_reason: str = ""
    tokens: int = 0
    latency_ms: float = 0.0


TraceHook = Callable[[TraceEvent], None]


class Tracer:
    """Thread-safe JSONL tracer writing to `data/traces/{session_id}.jsonl`."""

    def __init__(
        self,
        session_id: str,
        traces_dir: Path | str = "data/traces",
        hooks: list[TraceHook] | None = None,
    ) -> None:
        self.session_id = session_id or "default"
        self.traces_dir = Path(traces_dir)
        self.traces_dir.mkdir(parents=True, exist_ok=True)
        self.trace_path = self.traces_dir / f"{self.session_id}.jsonl"
        self.hooks: list[TraceHook] = list(hooks or [])
        self._lock = threading.Lock()

    def register_hook(self, hook: TraceHook) -> None:
        """Register an external observability hook (e.g. OpenTelemetry / Langfuse)."""
        with self._lock:
            self.hooks.append(hook)

    def log(
        self,
        node: str,
        route: str | None = None,
        attempt: int = 1,
        input_summary: Any = "",
        output_summary: Any = "",
        decision_reason: str = "",
        tokens: int = 0,
        latency_ms: float = 0.0,
    ) -> TraceEvent:
        """Append a JSONL trace line and notify all registered hooks."""
        event = TraceEvent(
            timestamp=datetime.now(UTC).isoformat(),
            session_id=self.session_id,
            node=node,
            route=route,
            attempt=attempt,
            input_summary=input_summary,
            output_summary=output_summary,
            decision_reason=decision_reason,
            tokens=int(tokens),
            latency_ms=round(float(latency_ms), 2),
        )

        with self._lock:
            with self.trace_path.open("a", encoding="utf-8") as f:
                f.write(event.model_dump_json() + "\n")
            hooks_snapshot = list(self.hooks)

        for hook in hooks_snapshot:
            hook(event)

        return event
