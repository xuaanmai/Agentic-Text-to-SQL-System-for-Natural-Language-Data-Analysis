"""Unit tests for programmatic numeric grounding (`check_grounding`)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from ask2insight.agents.verifier import check_grounding
from ask2insight.state import Evidence, Finding, Insight, NumberRef


def _make_evidence(tmp_path: Path, eid: str, data: dict[str, list[float]]) -> dict[str, Evidence]:
    pq = tmp_path / f"{eid}.parquet"
    df = pd.DataFrame(data)
    df.to_parquet(pq, index=False)
    return {
        eid: Evidence(
            id=eid,
            task_id="t1",
            parquet_path=str(pq),
            n_rows=len(df),
            columns=list(df.columns),
        )
    }


def test_grounding_exact_number_passes(tmp_path: Path) -> None:
    evidences = _make_evidence(tmp_path, "e1", {"revenue": [1250.0]})
    insight = Insight(
        headline="Tổng doanh thu đạt 1250.0.",
        findings=[
            Finding(
                text="Doanh thu ghi nhận đúng 1250.0.",
                refs=[NumberRef(value=1250.0, evidence_id="e1", column="revenue", source="sql")],
            )
        ],
    )

    ok, ungrounded = check_grounding(insight, evidences, {})
    assert ok is True
    assert ungrounded == []


def test_grounding_rounded_percentage_within_tolerance_passes(tmp_path: Path) -> None:
    evidences = _make_evidence(tmp_path, "e1", {"conversion_rate": [0.12346]})
    insight = Insight(
        headline="Tỷ lệ chuyển đổi đạt 12.35%.",
        findings=[
            Finding(
                text="Tỷ lệ chuyển đổi là 12.35%.",
                refs=[
                    NumberRef(
                        value=12.35,
                        evidence_id="e1",
                        column="conversion_rate",
                        source="sql",
                    )
                ],
            )
        ],
    )

    ok, ungrounded = check_grounding(insight, evidences, {})
    assert ok is True
    assert ungrounded == []


def test_grounding_catches_fabricated_number_and_missing_evidence_id(tmp_path: Path) -> None:
    evidences = _make_evidence(tmp_path, "e1", {"revenue": [1250.0]})
    insight = Insight(
        headline="Doanh thu đạt 99999.",
        findings=[
            Finding(
                text="Mức doanh thu bịa là 99999.",
                refs=[NumberRef(value=99999, evidence_id="e99", column="revenue", source="sql")],
            )
        ],
    )

    ok, ungrounded = check_grounding(insight, evidences, {})
    assert ok is False
    assert "99999" in ungrounded
    assert "invalid_evidence_id:e99" in ungrounded


def test_grounding_ignores_iso_timestamps_and_dates(tmp_path: Path) -> None:
    evidences = _make_evidence(tmp_path, "e1", {"total_rows": [1877.0]})
    insight = Insight(
        headline="Bộ dữ liệu gồm 1877 bản ghi tỷ giá ghi nhận lúc 2026-10-05T09:06:30+07:00.",
        findings=[
            Finding(
                text=(
                    "Mốc thời gian mẫu từ 05/10/2026 09:06:30 đến 2026-10-05T09:06:30+07:00 "
                    "với tổng 1877 dòng."
                ),
                refs=[
                    NumberRef(
                        value=1877.0,
                        evidence_id="e1",
                        column="total_rows",
                        source="sql",
                    )
                ],
            )
        ],
    )

    ok, ungrounded = check_grounding(insight, evidences, {})
    assert ok is True
    assert ungrounded == []
