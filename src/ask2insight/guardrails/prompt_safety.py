"""Prompt injection defense utilities wrapping untrusted data blocks."""

from __future__ import annotations


def wrap_untrusted_data(label: str, text: str) -> str:
    """Wrap raw data values in an explicit `<data>` boundary to prevent prompt injection."""
    safe_label = label.replace('"', "'").strip()
    safe_text = text.replace("</data>", "&lt;/data&gt;")
    return f'<data label="{safe_label}">\n{safe_text}\n</data>'
