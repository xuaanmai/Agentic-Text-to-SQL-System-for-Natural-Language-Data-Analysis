"""Base LLM client interface and structured JSON completion helper."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import Literal, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


class LLMMessage(BaseModel):
    """Single message in an LLM conversation."""

    role: Literal["system", "user", "assistant"]
    content: str


class LLMResponse(BaseModel):
    """Response returned by an LLM client."""

    content: str
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: float = 0.0


def _extract_json_block(text: str) -> str:
    """Extract JSON content from a markdown ```json block or outermost {...} pair."""
    fence_match = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()

    generic_fence = re.search(r"```\s*(.*?)\s*```", text, re.DOTALL)
    if generic_fence:
        candidate = generic_fence.group(1).strip()
        if candidate.startswith("{") and candidate.endswith("}"):
            return candidate

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        return text[start : end + 1]

    return text.strip()


class LLMClient(ABC):
    """Abstract base class for all LLM providers."""

    @abstractmethod
    def complete(
        self,
        messages: list[LLMMessage],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        """Generate a completion for the given conversation messages."""

    def complete_json(
        self,
        messages: list[LLMMessage],
        response_model: type[T],
        max_retries: int = 1,
    ) -> tuple[T, LLMResponse]:
        """Complete a prompt and parse/validate the output into `response_model`."""
        working_messages = list(messages)
        total_prompt_tokens = 0
        total_completion_tokens = 0
        total_latency_ms = 0.0

        for attempt in range(max_retries + 1):
            response = self.complete(working_messages)
            total_prompt_tokens += response.prompt_tokens
            total_completion_tokens += response.completion_tokens
            total_latency_ms += response.latency_ms

            json_str = _extract_json_block(response.content)
            try:
                parsed = response_model.model_validate_json(json_str)
                aggregated_response = LLMResponse(
                    content=response.content,
                    model=response.model,
                    prompt_tokens=total_prompt_tokens,
                    completion_tokens=total_completion_tokens,
                    total_tokens=total_prompt_tokens + total_completion_tokens,
                    latency_ms=total_latency_ms,
                )
                return parsed, aggregated_response
            except (ValidationError, json.JSONDecodeError) as err:
                if attempt >= max_retries:
                    raise
                working_messages.append(
                    LLMMessage(role="assistant", content=response.content)
                )
                working_messages.append(
                    LLMMessage(
                        role="user",
                        content=(
                            f"JSON sai định dạng: {err}. "
                            "Hãy trả lại đúng JSON hợp lệ."
                        ),
                    )
                )

        raise RuntimeError("Unreachable")
