"""Prompt template loader and renderer for markdown prompts with YAML front-matter."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

PROMPTS_DIR = Path(__file__).resolve().parent


def load_prompt(name: str) -> tuple[dict[str, Any], str]:
    """Load a markdown prompt file by name and separate its YAML front-matter."""
    filename = name if name.endswith(".md") else f"{name}.md"
    path = PROMPTS_DIR / filename
    if not path.exists():
        raise FileNotFoundError(f"Không tìm thấy file prompt: {path}")

    raw = path.read_text(encoding="utf-8")
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            metadata = yaml.safe_load(parts[1]) or {}
            body = parts[2].lstrip("\r\n")
            return metadata, body

    return {}, raw


def render_prompt(name: str, **kwargs: Any) -> str:
    """Load a prompt template and format placeholders with the provided keyword arguments."""
    _, body = load_prompt(name)
    return body.format(**kwargs)
