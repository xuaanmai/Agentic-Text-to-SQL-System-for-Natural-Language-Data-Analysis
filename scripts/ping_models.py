"""Diagnostic script to ping both the primary reasoning LLM and SQL generation model."""

from __future__ import annotations

import sys
import time

from ask2insight.api import _build_default_llm
from ask2insight.config import load_config
from ask2insight.llm.base import LLMMessage
from ask2insight.models.sql_generation import ArcticClient


def ping_reasoning_llm() -> bool:
    """Send a minimal completion request to the configured primary reasoning LLM."""
    cfg = load_config("configs/default.yaml")
    print(
        f"[1/2] Pinging Reasoning LLM: provider={cfg.llm.provider} "
        f"model={cfg.llm.model} base_url={cfg.llm.base_url or '(default)'}"
    )

    llm = _build_default_llm(cfg)
    if llm is None:
        print("  [FAIL] Chưa cấu hình đủ API key hoặc base_url trong .env cho LLM.")
        return False

    t0 = time.perf_counter()
    try:
        resp = llm.complete(
            [LLMMessage(role="user", content="Reply with exactly one word: PONG")],
            max_tokens=16,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000
        print(
            f"  [OK] {elapsed_ms:.0f}ms | tokens={resp.total_tokens} | "
            f"reply={resp.content.strip()!r}"
        )
        return True
    except Exception as exc:  # noqa: BLE001
        elapsed_ms = (time.perf_counter() - t0) * 1000
        print(f"  [FAIL] ({elapsed_ms:.0f}ms) {type(exc).__name__}: {exc}")
        return False


def ping_sql_model() -> bool:
    """Send a minimal SQL generation request to the configured Arctic/SQL model."""
    cfg = load_config("configs/default.yaml")
    print(
        f"[2/2] Pinging SQL Generation Model: backend={cfg.arctic.backend} "
        f"model={cfg.arctic.model} base_url={cfg.arctic.base_url}"
    )

    arctic = ArcticClient(config=cfg.arctic)
    t0 = time.perf_counter()
    try:
        clean_sql, _ = arctic.generate(
            "Database Engine: DuckDB\nQuestion: Return 1\nOutput ONLY: ```sql\nSELECT 1\n```",
            max_tokens=64,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000
        print(f"  [OK] {elapsed_ms:.0f}ms | sql={clean_sql!r}")
        return True
    except Exception as exc:  # noqa: BLE001
        elapsed_ms = (time.perf_counter() - t0) * 1000
        print(f"  [FAIL] ({elapsed_ms:.0f}ms) {type(exc).__name__}: {exc}")
        return False


def main() -> int:
    ok_llm = ping_reasoning_llm()
    ok_sql = ping_sql_model()
    return 0 if (ok_llm and ok_sql) else 1


if __name__ == "__main__":
    sys.exit(main())
