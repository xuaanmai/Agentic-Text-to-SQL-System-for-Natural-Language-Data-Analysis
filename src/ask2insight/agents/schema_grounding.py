"""Schema grounding agent (v1): inspect DuckDB schema and profile representative columns."""

from __future__ import annotations

import re

from ask2insight.config import AppConfig
from ask2insight.state import AgentState, ColumnProfile
from ask2insight.tools.profile import profile_column
from ask2insight.tools.schema import get_schema


def _column_family_key(col_name: str) -> str:
    """Collapse trailing numeric suffixes (e.g. col_1, col2, rev_2025) to a family key."""
    base = re.sub(r"(?:_|-)?\d+$", "", col_name.strip().lower())
    return base or col_name.strip().lower()


def run_schema_grounding(
    state: AgentState,
    config: AppConfig | None = None,
) -> AgentState:
    """Inspect schema from DuckDB and profile representative columns per table."""
    cfg = config or AppConfig()
    schema = get_schema(state.db_path, dataset_id=state.dataset_id)

    profiles: list[ColumnProfile] = []
    for table in schema.tables:
        seen_families: set[tuple[str, str]] = set()
        for col in table.columns:
            family_key = (_column_family_key(col.name), col.dtype.upper())
            if family_key in seen_families:
                continue
            seen_families.add(family_key)

            profiles.append(
                profile_column(
                    db_path=state.db_path,
                    schema=schema,
                    table=table.name,
                    column=col.name,
                    top_n=20,
                    pii_patterns=cfg.guardrails.pii_column_patterns,
                    enable_pii_masking=cfg.guardrails.enable_pii_masking,
                )
            )

    schema.profiles = profiles
    state.schema_ctx = schema
    return state
