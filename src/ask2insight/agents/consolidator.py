"""Stage 4 Consolidator agent persisting task DataFrames as Parquet Evidence Store."""

from __future__ import annotations

import re
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

from ask2insight.config import AppConfig
from ask2insight.guardrails.pii import mask_dataframe_records, mask_pii_value
from ask2insight.state import AgentState, Evidence


def _to_json_safe(value: Any) -> Any:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, (datetime, date, time, pd.Timestamp)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "item"):
        return value.item()
    return value


def _compute_summary(
    df: pd.DataFrame,
    max_rows_to_llm: int,
    pii_patterns: list[str] | None = None,
    enable_pii_masking: bool = True,
) -> dict[str, Any]:
    raw_head = df.head(max_rows_to_llm).to_dict(orient="records")
    head = [{str(k): _to_json_safe(v) for k, v in row.items()} for row in raw_head]
    head = mask_dataframe_records(head, patterns=pii_patterns, enabled=enable_pii_masking)

    numeric_stats: dict[str, dict[str, float]] = {}
    for col in df.select_dtypes(include="number").columns:
        series = df[col].dropna()
        if series.empty:
            continue
        numeric_stats[str(col)] = {
            "min": float(series.min()),
            "max": float(series.max()),
            "mean": float(series.mean()),
            "median": float(series.median()),
            "p25": float(series.quantile(0.25)),
            "p75": float(series.quantile(0.75)),
            "sum": float(series.sum()),
        }

    categorical_top: dict[str, list[dict[str, Any]]] = {}
    for col in df.select_dtypes(include=["object", "string", "category"]).columns:
        vc = df[col].dropna().astype(str).value_counts().head(10)
        if not vc.empty:
            categorical_top[str(col)] = [
                {
                    "value": mask_pii_value(
                        str(col),
                        str(k),
                        patterns=pii_patterns,
                        enabled=enable_pii_masking,
                    ),
                    "count": int(v),
                }
                for k, v in vc.items()
            ]

    return {
        "head": head,
        "numeric_stats": numeric_stats,
        "categorical_top": categorical_top,
    }


def _next_evidence_index(evidences: dict[str, Evidence]) -> int:
    max_idx = 0
    for eid in evidences:
        match = re.match(r"^e(\d+)$", eid.strip(), flags=re.IGNORECASE)
        if match:
            max_idx = max(max_idx, int(match.group(1)))
    return max_idx + 1


def run_consolidator(
    state: AgentState,
    config: AppConfig | None = None,
) -> AgentState:
    """Persist completed task DataFrames to Parquet and compute summary Evidence records."""
    cfg = config or AppConfig()
    session_id = state.session_id or "default"
    evidence_dir = Path(cfg.data_dir) / "evidence" / session_id
    evidence_dir.mkdir(parents=True, exist_ok=True)

    next_idx = _next_evidence_index(state.evidences)

    for task in state.tasks:
        if task.status != "done" or task.evidence_id:
            continue

        df = state._raw_results.get(task.id)
        if not isinstance(df, pd.DataFrame):
            continue

        eid = f"e{next_idx}"
        next_idx += 1

        parquet_path = evidence_dir / f"{eid}.parquet"
        df.to_parquet(parquet_path, index=False)

        summary = _compute_summary(
            df,
            max_rows_to_llm=cfg.limits.max_rows_to_llm,
            pii_patterns=cfg.guardrails.pii_column_patterns,
            enable_pii_masking=cfg.guardrails.enable_pii_masking,
        )
        evidence = Evidence(
            id=eid,
            task_id=task.id,
            sql=task.sql,
            parquet_path=str(parquet_path),
            n_rows=len(df),
            columns=[str(c) for c in df.columns],
            summary=summary,
        )
        state.evidences[eid] = evidence
        task.evidence_id = eid

    return state
