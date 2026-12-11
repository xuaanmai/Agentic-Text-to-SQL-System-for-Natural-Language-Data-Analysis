"""Stage 6 Verifier agent: programmatic numeric grounding and independent LLM review."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import pandas as pd
from pydantic import BaseModel, Field, ValidationError

from ask2insight.budget import BudgetController
from ask2insight.guardrails.prompt_safety import wrap_untrusted_data
from ask2insight.llm.base import LLMClient, LLMMessage
from ask2insight.prompts.loader import render_prompt
from ask2insight.state import AgentState, Evidence, Insight, VerifierReport

_NUMBER_RE = re.compile(
    r"(?<![a-zA-Z0-9_])[-+]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?)%?"
)
_DATETIME_SPAN_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?\b"
    r"|\b\d{1,2}/\d{1,2}/\d{2,4}\b"
    r"|\b\d{1,2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:?\d{2})?\b"
)


class VerifierInterpretationOutput(BaseModel):
    """Structured output returned by the independent Verifier LLM."""

    interpretation_ok: bool = True
    sufficient: bool = True
    missing_questions: list[str] = Field(default_factory=list)
    reason: str = ""


def _add_numeric(target: set[float], value: Any) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        fval = float(value)
        if math.isfinite(fval):
            target.add(fval)
            target.add(fval * 100.0)


def _collect_recursive_numbers(obj: Any, target: set[float]) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        _add_numeric(target, obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            _collect_recursive_numbers(v, target)
    elif isinstance(obj, (list, tuple, set)):
        for item in obj:
            _collect_recursive_numbers(item, target)


def _collect_valid_numbers(
    evidences: dict[str, Evidence],
    python_outputs: dict[str, Any] | None,
    extra_data: Any = None,
) -> set[float]:
    valid_nums: set[float] = set()

    for ev in evidences.values():
        _add_numeric(valid_nums, ev.n_rows)
        _add_numeric(valid_nums, len(ev.columns))
        _collect_recursive_numbers(ev.summary, valid_nums)

        if ev.parquet_path and Path(ev.parquet_path).exists():
            df = pd.read_parquet(ev.parquet_path)
            _add_numeric(valid_nums, len(df))
            for col in df.select_dtypes(include="number").columns:
                series = df[col].dropna()
                if series.empty:
                    continue
                for val in series.tolist():
                    _add_numeric(valid_nums, val)
                _add_numeric(valid_nums, float(series.sum()))
                _add_numeric(valid_nums, float(series.mean()))
                _add_numeric(valid_nums, float(series.min()))
                _add_numeric(valid_nums, float(series.max()))
                _add_numeric(valid_nums, float(series.median()))
                _add_numeric(valid_nums, int(series.count()))

    if python_outputs:
        _collect_recursive_numbers(python_outputs, valid_nums)

    if extra_data:
        _collect_recursive_numbers(extra_data, valid_nums)

    return valid_nums


def _parse_number_token(raw: str) -> float | None:
    s = raw.strip().rstrip("%")
    if not s:
        return None
    if re.fullmatch(r"[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", s):
        s = s.replace(",", "")
    elif "," in s and "." not in s:
        s = s.replace(",", ".")
    try:
        val = float(s)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def _should_ignore_match(text: str, match: re.Match[str], val: float) -> bool:
    start, end = match.span()
    token = match.group(0)

    # Ignore list item ordinals like "1. " or "2) " at start of line
    prefix_line = text[:start].rsplit("\n", 1)[-1].strip()
    if not prefix_line and end < len(text) and text[end : end + 1] in (".", ")"):
        return True

    # Ignore 4-digit years (1900..2100) adjacent to "năm"
    if (
        not token.endswith("%")
        and val.is_integer()
        and 1900 <= int(val) <= 2100
    ):
        before = text[max(0, start - 10) : start].lower()
        after = text[end : min(len(text), end + 10)].lower()
        if "năm" in before or "năm" in after:
            return True

    return False


def check_grounding(
    insight: Insight,
    evidences: dict[str, Evidence],
    python_outputs: dict[str, Any] | None = None,
    extra_data: Any = None,
) -> tuple[bool, list[str]]:
    """Verify every numeric claim in `insight` against Evidence Parquet and Python outputs."""
    valid_nums = _collect_valid_numbers(evidences, python_outputs, extra_data=extra_data)
    ungrounded: list[str] = []

    for finding in insight.findings:
        for ref in finding.refs:
            if ref.source != "python" and ref.evidence_id not in evidences:
                ungrounded.append(f"invalid_evidence_id:{ref.evidence_id}")

    texts = [
        insight.headline,
        *(f.text for f in insight.findings),
        *insight.anomalies,
    ]
    for text in texts:
        cleaned_text = _DATETIME_SPAN_RE.sub(" ", text)
        for match in _NUMBER_RE.finditer(cleaned_text):
            raw = match.group(0)
            val = _parse_number_token(raw)
            if val is None or _should_ignore_match(cleaned_text, match, val):
                continue

            matched = any(
                abs(val - u) <= max(0.01, 0.01 * abs(u))
                for u in valid_nums
            )
            if not matched:
                ungrounded.append(raw)

    return len(ungrounded) == 0, ungrounded


def run_verifier(
    state: AgentState,
    llm: LLMClient | None,
    budget: BudgetController,
) -> AgentState:
    """Run programmatic grounding check and independent LLM sufficiency/interpretation review."""
    if state.insight is None:
        state.verifier = VerifierReport(
            grounding_ok=False,
            ungrounded=["Không có Insight để kiểm định."],
            interpretation_ok=False,
            sufficient=False,
            missing_questions=[state.question],
        )
        return state

    catalog_data: Any = None
    if state.db_path:
        catalog_path = Path(state.db_path).parent / "column_catalog.json"
        if catalog_path.exists():
            try:
                catalog_data = json.loads(catalog_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                catalog_data = None

    grounding_ok, ungrounded = check_grounding(
        insight=state.insight,
        evidences=state.evidences,
        python_outputs=state.python_outputs,
        extra_data=catalog_data,
    )

    interp = VerifierInterpretationOutput()
    if llm is not None and budget.check() is None:
        criteria_text = (
            "\n".join(f"- {c}" for c in state.plan.success_criteria)
            if state.plan and state.plan.success_criteria
            else f"- Trả lời đầy đủ câu hỏi: {state.question}"
        )
        ev_payload = {
            eid: {"n_rows": ev.n_rows, "columns": ev.columns, "summary": ev.summary}
            for eid, ev in state.evidences.items()
        }
        prompt = render_prompt(
            "verifier_interpretation",
            question=state.question,
            success_criteria=criteria_text,
            evidences_summary=wrap_untrusted_data(
                "evidences_summary",
                json.dumps(ev_payload, ensure_ascii=False, default=str),
            ),
            insight_json=wrap_untrusted_data(
                "insight",
                state.insight.model_dump_json(indent=2),
            ),
        )
        try:
            interp, resp = llm.complete_json(
                messages=[LLMMessage(role="user", content=prompt)],
                response_model=VerifierInterpretationOutput,
                max_retries=1,
            )
            budget.record_llm_call(resp.prompt_tokens, resp.completion_tokens)
        except (ValidationError, json.JSONDecodeError, ValueError):
            budget.record_llm_call(0, 0)
            interp = VerifierInterpretationOutput()

    state.verifier = VerifierReport(
        grounding_ok=grounding_ok,
        ungrounded=ungrounded,
        interpretation_ok=interp.interpretation_ok,
        sufficient=interp.sufficient,
        missing_questions=interp.missing_questions,
    )
    return state
