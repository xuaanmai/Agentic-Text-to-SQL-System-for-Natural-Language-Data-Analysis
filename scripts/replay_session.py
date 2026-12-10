"""CLI and library utility to replay and summarize a session trace JSONL file."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def replay_session(jsonl_path: Path | str, *, verbose: bool = True) -> dict[str, Any]:
    """Read a trace JSONL file, print timeline, and return aggregate session metrics."""
    path = Path(jsonl_path)
    if not path.exists():
        raise FileNotFoundError(f"Không tìm thấy file trace: {path}")

    events: list[dict[str, Any]] = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    total_tokens = 0
    total_latency_ms = 0.0
    repairs = 0
    replans = 0
    outer_loops = 0

    lines: list[str] = [f"=== Replay Session: {path.name} ({len(events)} bước) ==="]
    for idx, ev in enumerate(events, start=1):
        node = str(ev.get("node", ""))
        route = ev.get("route") or "-"
        attempt = int(ev.get("attempt", 1))
        tokens = int(ev.get("tokens", 0))
        latency_ms = float(ev.get("latency_ms", 0.0))
        reason = str(ev.get("decision_reason", ""))

        total_tokens += tokens
        total_latency_ms += latency_ms

        node_lower = node.lower()
        reason_lower = reason.lower()
        if attempt > 1 or "repair" in node_lower or "repair" in reason_lower:
            repairs += 1
        if "replan" in node_lower or "replan" in reason_lower:
            replans += 1
        if "outer_loop" in node_lower or "outer_loop" in reason_lower:
            outer_loops += 1

        lines.append(
            f"[{idx:02d}] {ev.get('timestamp', '')} | node={node} | route={route} "
            f"| attempt={attempt} | tokens={tokens} | {latency_ms:.1f}ms | {reason}"
        )

    lines.append("--- Tổng hợp ---")
    lines.append(f"Tổng số bước   : {len(events)}")
    lines.append(f"Tổng token     : {total_tokens}")
    lines.append(f"Tổng thời gian : {total_latency_ms:.1f} ms")
    lines.append(f"Số lần repair  : {repairs}")
    lines.append(f"Số lần replan  : {replans}")
    lines.append(f"Số outer_loop  : {outer_loops}")

    report_text = "\n".join(lines)
    if verbose:
        print(report_text)

    return {
        "events": events,
        "total_steps": len(events),
        "total_tokens": total_tokens,
        "total_latency_ms": round(total_latency_ms, 2),
        "repairs": repairs,
        "replans": replans,
        "outer_loops": outer_loops,
        "report": report_text,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay an Ask2Insight session trace JSONL.")
    parser.add_argument("jsonl_path", type=Path, help="Path to data/traces/{session_id}.jsonl")
    args = parser.parse_args()
    replay_session(args.jsonl_path, verbose=True)


if __name__ == "__main__":
    main()
