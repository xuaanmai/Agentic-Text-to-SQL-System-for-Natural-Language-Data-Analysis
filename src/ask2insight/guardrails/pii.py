"""PII detection and masking guardrails for tabular data sent to LLMs."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

REDACTED = "[REDACTED]"

DEFAULT_PII_PATTERNS: tuple[str, ...] = (
    "email",
    "phone",
    "sdt",
    "cccd",
    "cmnd",
    "address",
)

_EMAIL_RE = re.compile(r"[\w.-]+@[\w.-]+\.\w+")
_VN_PHONE_RE = re.compile(r"(?:\+84|0)[35789]\d{8}\b")
_CCCD_RE = re.compile(r"\b\d{12}\b")


def is_pii_column(col_name: str, patterns: Sequence[str] | None = None) -> bool:
    """Return True if `col_name` matches any configured PII column pattern."""
    active_patterns = DEFAULT_PII_PATTERNS if patterns is None else patterns
    col_lower = col_name.lower()
    return any(p.lower() in col_lower for p in active_patterns if p)


def mask_pii_value(
    col_name: str,
    value: Any,
    patterns: Sequence[str] | None = None,
    *,
    enabled: bool = True,
) -> Any:
    """Mask PII values by column name pattern or regex (email, VN phone, 12-digit CCCD)."""
    if not enabled or value is None:
        return value

    if is_pii_column(col_name, patterns):
        return REDACTED

    if isinstance(value, str):
        masked = _EMAIL_RE.sub(REDACTED, value)
        masked = _VN_PHONE_RE.sub(REDACTED, masked)
        masked = _CCCD_RE.sub(REDACTED, masked)
        return masked

    return value


def mask_dataframe_records(
    records: list[dict[str, Any]],
    patterns: Sequence[str] | None = None,
    *,
    enabled: bool = True,
) -> list[dict[str, Any]]:
    """Mask PII across a list of row dictionaries."""
    if not enabled:
        return records
    return [
        {
            col: mask_pii_value(col, val, patterns=patterns, enabled=True)
            for col, val in row.items()
        }
        for row in records
    ]
