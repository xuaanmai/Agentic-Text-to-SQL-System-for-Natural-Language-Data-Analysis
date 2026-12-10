"""Thread-safe execution budget controller and SQL normalization hashing."""

from __future__ import annotations

import hashlib
import threading
import time

import sqlglot
from sqlglot.errors import ParseError, TokenError

from ask2insight.config import LimitsConfig
from ask2insight.state import BudgetState


class BudgetController:
    """Tracks LLM calls, token usage, loop counters, and elapsed wall-clock time."""

    def __init__(
        self,
        limits: LimitsConfig | None = None,
        state: BudgetState | None = None,
    ) -> None:
        self.limits = limits or LimitsConfig()
        self.state = state or BudgetState()
        self._lock = threading.Lock()

    def record_llm_call(self, prompt_tokens: int = 0, completion_tokens: int = 0) -> None:
        """Increment LLM call count and accumulate token usage."""
        with self._lock:
            self.state.llm_calls += 1
            self.state.prompt_tokens += max(0, prompt_tokens)
            self.state.completion_tokens += max(0, completion_tokens)

    def record_replan(self) -> None:
        """Increment replan counter."""
        with self._lock:
            self.state.replans += 1

    def record_outer_loop(self) -> None:
        """Increment outer verification-replan loop counter."""
        with self._lock:
            self.state.outer_loops += 1

    def check(self) -> str | None:
        """Update elapsed time and return a stop reason if any budget limit is exceeded."""
        with self._lock:
            self.state.elapsed_s = time.monotonic() - self.state.started_at
            total_tokens = self.state.prompt_tokens + self.state.completion_tokens

            if self.state.llm_calls > self.limits.max_llm_calls:
                return (
                    f"Vượt giới hạn số lần gọi LLM "
                    f"({self.state.llm_calls}/{self.limits.max_llm_calls})"
                )
            if total_tokens > self.limits.max_tokens:
                return f"Vượt giới hạn token ({total_tokens}/{self.limits.max_tokens})"
            if self.state.elapsed_s > self.limits.max_elapsed_seconds:
                return (
                    f"Vượt giới hạn thời gian "
                    f"({self.state.elapsed_s:.1f}s/{self.limits.max_elapsed_seconds}s)"
                )
            return None

    @staticmethod
    def hash_sql(sql: str) -> str:
        """Normalize DuckDB SQL via sqlglot transpile and return its SHA-256 hex digest."""
        try:
            transpiled = sqlglot.transpile(sql, read="duckdb", write="duckdb")
            normalized = transpiled[0] if transpiled else sql.strip()
        except (ParseError, TokenError, IndexError):
            normalized = sql.strip()
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()
