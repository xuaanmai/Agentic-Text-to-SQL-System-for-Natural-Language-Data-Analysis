"""Base tool abstractions and structured result/error models."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel


class ToolError(BaseModel):
    """Structured error returned by a tool execution."""

    code: str
    message: str
    suggested_fix: str | None = None


class ToolResult(BaseModel):
    """Uniform result wrapper returned by all Ask2Insight tools."""

    ok: bool
    data: Any = None
    error: ToolError | None = None

    @classmethod
    def success(cls, data: Any = None) -> ToolResult:
        """Create a successful ToolResult."""
        return cls(ok=True, data=data, error=None)

    @classmethod
    def fail(
        cls,
        code: str,
        message: str,
        suggested_fix: str | None = None,
    ) -> ToolResult:
        """Create a failed ToolResult with a structured ToolError."""
        return cls(
            ok=False,
            data=None,
            error=ToolError(code=code, message=message, suggested_fix=suggested_fix),
        )


class BaseTool(ABC):
    """Abstract base class for all tools in Ask2Insight."""

    name: str = ""
    description: str = ""

    @abstractmethod
    def run(self, *args: Any, **kwargs: Any) -> ToolResult:
        """Execute the tool and return a ToolResult."""
