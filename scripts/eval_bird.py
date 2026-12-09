"""Inference and evaluation script for the BIRD Text-to-SQL benchmark."""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import time
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from ask2insight.agents.schema_grounding import run_schema_grounding
from ask2insight.config import AppConfig, load_config
from ask2insight.graph import Ask2InsightGraph
from ask2insight.models.sql_generation import ArcticClient
from ask2insight.state import AgentState, SchemaContext
from ask2insight.tools.sql_generate import generate_and_select_best_sql


def resolve_sqlite_path(db_root: Path, db_id: str) -> Path:
    """Resolve `{db_id}.sqlite` under `db_root` or nested `db_root/dev_databases`."""
    direct = db_root / db_id / f"{db_id}.sqlite"
    if direct.exists():
        return direct
    nested = db_root / "dev_databases" / db_id / f"{db_id}.sqlite"
    if nested.exists():
        return nested
    raise FileNotFoundError(
        f"Không tìm thấy file SQLite cho '{db_id}' tại '{direct}' hoặc '{nested}'"
    )


def convert_sqlite_to_duckdb(sqlite_path: Path, duckdb_path: Path) -> Path:
    """Convert a SQLite database file to DuckDB once and cache it on disk."""
    if duckdb_path.exists():
        return duckdb_path

    duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = duckdb_path.with_suffix(".duckdb.tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    uri = f"file:{sqlite_path.resolve()}?mode=ro"
    with (
        sqlite3.connect(uri, uri=True) as s_con,
        duckdb.connect(str(tmp_path), read_only=False) as d_con,
    ):
        tables = [
            row[0]
            for row in s_con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        ]
        for table_name in tables:
            df = pd.read_sql_query(f'SELECT * FROM "{table_name}"', s_con)
            d_con.register("_bird_tmp_df", df)
            d_con.execute(f'CREATE OR REPLACE TABLE "{table_name}" AS SELECT * FROM _bird_tmp_df')
            d_con.unregister("_bird_tmp_df")

    tmp_path.replace(duckdb_path)
    return duckdb_path


def _normalize_value(val: Any) -> Any:
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, (int, float)):
        return round(float(val), 4)
    return str(val).strip()


def canonicalize_rows(rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """Canonicalize query result rows as a sorted multiset for EX comparison."""
    normalized = [tuple(_normalize_value(cell) for cell in row) for row in rows]
    normalized.sort(key=lambda r: tuple("" if x is None else str(x) for x in r))
    return normalized


def execute_sqlite_gold(sqlite_path: Path, sql: str, timeout_s: float = 30.0) -> tuple[list[tuple[Any, ...]] | None, float, str | None]:
    """Execute gold SQL against the read-only SQLite database and return `(rows, elapsed_ms, error)`."""
    uri = f"file:{sqlite_path.resolve()}?mode=ro"
    t0 = time.perf_counter()
    try:
        with sqlite3.connect(uri, uri=True, timeout=timeout_s) as con:
            rows = con.execute(sql).fetchall()
        elapsed_ms = max(0.01, (time.perf_counter() - t0) * 1000)
        return rows, elapsed_ms, None
    except sqlite3.Error as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000
        return None, elapsed_ms, str(exc)


def compute_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute EX, VES, valid SQL rate, latency, and difficulty breakdown."""
    total = len(records)
    if total == 0:
        return {"total": 0, "ex": 0.0, "ves": 0.0, "valid_sql_rate": 0.0}

    ex_hits = sum(1 for r in records if r.get("ex_match"))
    valid_hits = sum(1 for r in records if r.get("pred_valid"))
    ves_sum = sum(float(r.get("ves_score", 0.0)) for r in records)

    latencies = sorted(float(r.get("total_latency_ms", 0.0)) for r in records)
    p50 = latencies[total // 2]
    p95 = latencies[min(total - 1, int(total * 0.95))]

    by_diff: dict[str, dict[str, Any]] = {}
    for diff in ("simple", "moderate", "challenging"):
        sub = [r for r in records if r.get("difficulty") == diff]
        if sub:
            by_diff[diff] = {
                "count": len(sub),
                "ex": round(sum(1 for r in sub if r.get("ex_match")) / len(sub), 4),
                "ves": round(sum(float(r.get("ves_score", 0.0)) for r in sub) / len(sub), 4),
            }

    return {
        "total": total,
        "ex": round(ex_hits / total, 4),
        "ves": round(ves_sum / total, 4),
        "valid_sql_rate": round(valid_hits / total, 4),
        "avg_latency_ms": round(sum(latencies) / total, 2),
        "p50_latency_ms": round(p50, 2),
        "p95_latency_ms": round(p95, 2),
        "by_difficulty": by_diff,
    }


def evaluate_bird(
    bird_json: Path,
    db_root: Path,
    cache_dir: Path,
    output_jsonl: Path,
    config: AppConfig,
    arctic_client: ArcticClient,
    mode: str = "single",
    use_evidence: bool = True,
    limit: int | None = None,
    resume: bool = False,
) -> dict[str, Any]:
    """Run Ask2Insight Text2SQL inference and compute EX/VES metrics over a BIRD split."""
    samples: list[dict[str, Any]] = json.loads(bird_json.read_text(encoding="utf-8"))
    if limit is not None:
        samples = samples[:limit]

    existing_records: list[dict[str, Any]] = []
    done_ids: set[int] = set()
    if resume and output_jsonl.exists():
        for line in output_jsonl.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                existing_records.append(rec)
                done_ids.add(int(rec["question_id"]))

    output_jsonl.parent.mkdir(parents=True, exist_ok=True)
    graph = Ask2InsightGraph(config=config, arctic_client=arctic_client)
    records = list(existing_records)
    schema_cache: dict[str, SchemaContext] = {}

    write_mode = "a" if resume and output_jsonl.exists() else "w"
    total_samples = len(samples)
    with output_jsonl.open(write_mode, encoding="utf-8") as out_f:
        for idx, item in enumerate(samples, start=1):
            qid = int(item["question_id"])
            if qid in done_ids:
                continue

            db_id = str(item["db_id"])
            sqlite_path = resolve_sqlite_path(db_root, db_id)
            duckdb_path = convert_sqlite_to_duckdb(
                sqlite_path=sqlite_path,
                duckdb_path=cache_dir / f"{db_id}.duckdb",
            )

            if db_id not in schema_cache:
                grounded = run_schema_grounding(
                    AgentState(dataset_id=db_id, db_path=str(duckdb_path), question=""),
                    config,
                )
                assert grounded.schema_ctx is not None
                schema_cache[db_id] = grounded.schema_ctx
            schema_ctx = schema_cache[db_id]

            question = str(item["question"])
            evidence = str(item.get("evidence", "")).strip()
            full_question = f"{question}\nHint: {evidence}" if use_evidence and evidence else question

            t0 = time.perf_counter()
            pred_sql = ""
            pred_rows: list[tuple[Any, ...]] | None = None
            pred_exec_ms = 0.0
            pred_error: str | None = None

            if mode == "single":
                state = AgentState(
                    dataset_id=db_id,
                    db_path=str(duckdb_path),
                    question=full_question,
                    schema_context=schema_ctx,
                )
                out_state = graph.run_sql_only(state)
                if out_state.evidences:
                    ev = next(iter(out_state.evidences.values()))
                    pred_sql = ev.sql or ""
                    pred_exec_ms = float(ev.summary.get("elapsed_ms", 1.0))
                    raw_rows = ev.summary.get("preview_rows", [])
                    pred_rows = [tuple(r.values()) for r in raw_rows]
                else:
                    pred_error = out_state.stop_reason or "Failed"
            else:
                res = generate_and_select_best_sql(
                    arctic=arctic_client,
                    db_path=duckdb_path,
                    question=full_question,
                    schema_ctx=schema_ctx,
                    timeout_s=float(config.limits.query_timeout_seconds),
                    max_result_rows=config.limits.max_result_rows,
                )
                if res.ok:
                    pred_sql = str(res.data["sql"])
                    pred_exec_ms = float(res.data["elapsed_ms"])
                    df = res.data["exec_data"]["df"]
                    pred_rows = list(df.itertuples(index=False, name=None))
                else:
                    pred_error = res.error.message if res.error else "Failed"

            total_latency_ms = (time.perf_counter() - t0) * 1000
            gold_rows, gold_exec_ms, gold_error = execute_sqlite_gold(
                sqlite_path=sqlite_path,
                sql=str(item["SQL"]),
                timeout_s=float(config.limits.query_timeout_seconds),
            )

            ex_match = False
            ves_score = 0.0
            if pred_rows is not None and gold_rows is not None:
                ex_match = canonicalize_rows(pred_rows) == canonicalize_rows(gold_rows)
                if ex_match:
                    ves_score = math.sqrt(max(0.01, gold_exec_ms) / max(0.01, pred_exec_ms))

            record = {
                "question_id": qid,
                "db_id": db_id,
                "difficulty": item.get("difficulty", "unknown"),
                "question": question,
                "gold_sql": item["SQL"],
                "pred_sql": pred_sql,
                "pred_valid": pred_rows is not None,
                "ex_match": ex_match,
                "ves_score": round(ves_score, 4),
                "pred_exec_ms": round(pred_exec_ms, 2),
                "gold_exec_ms": round(gold_exec_ms, 2),
                "total_latency_ms": round(total_latency_ms, 2),
                "pred_error": pred_error,
                "gold_error": gold_error,
            }
            out_f.write(json.dumps(record, ensure_ascii=False) + "\n")
            out_f.flush()
            records.append(record)
            running_ex = sum(1 for r in records if r.get("ex_match")) / len(records) * 100
            print(
                f"[{idx}/{total_samples}] qid={qid} db={db_id} "
                f"ex={int(ex_match)} running_ex={running_ex:.2f}% "
                f"latency={total_latency_ms:.0f}ms"
            )

    return compute_metrics(records)


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate Ask2Insight Text2SQL on BIRD.")
    parser.add_argument(
        "--bird-json",
        type=Path,
        default=Path("data/dev_20240627/dev.json"),
        help="Path to BIRD dev.json",
    )
    parser.add_argument(
        "--db-root",
        type=Path,
        default=Path("data/dev_20240627/dev_databases"),
        help="Path to BIRD dev_databases directory",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path("data/bird_duckdb_cache"),
        help="Directory to cache converted DuckDB files",
    )
    parser.add_argument(
        "--output-jsonl",
        type=Path,
        default=Path("data/traces/bird_eval_results.jsonl"),
        help="Output JSONL file for per-question results",
    )
    parser.add_argument(
        "--summary-json",
        type=Path,
        default=Path("data/traces/bird_eval_summary.json"),
        help="Output JSON file for aggregate metrics",
    )
    parser.add_argument("--mode", choices=["single", "best_of_n"], default="single")
    parser.add_argument("--no-evidence", action="store_true", help="Do not pass BIRD hints")
    parser.add_argument("--limit", type=int, default=None, help="Evaluate only first N questions")
    parser.add_argument("--resume", action="store_true", help="Resume from existing output JSONL")
    args = parser.parse_args()

    cfg = load_config("configs/default.yaml")
    # Ensure single-shot evaluation is not truncated to preview rows (e.g. 5 or 20)
    if args.mode == "single":
        cfg.limits.sql_only_preview_rows = cfg.limits.max_result_rows

    arctic = ArcticClient(config=cfg.arctic)
    summary = evaluate_bird(
        bird_json=args.bird_json,
        db_root=args.db_root,
        cache_dir=args.cache_dir,
        output_jsonl=args.output_jsonl,
        config=cfg,
        arctic_client=arctic,
        mode=args.mode,
        use_evidence=not args.no_evidence,
        limit=args.limit,
        resume=args.resume,
    )
    args.summary_json.parent.mkdir(parents=True, exist_ok=True)
    args.summary_json.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
