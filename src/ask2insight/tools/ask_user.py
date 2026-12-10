"""Tool for pausing the workflow and returning a clarification question to the user."""

from __future__ import annotations

from typing import Any

from ask2insight.state import AgentState, FinalResponse
from ask2insight.tools.base import BaseTool, ToolResult


def ask_user(
    clarify_question: str,
    state: AgentState | None = None,
) -> FinalResponse:
    """Package `clarify_question` into a `FinalResponse(route="clarify")`."""
    question_text = clarify_question.strip()
    response = FinalResponse(
        route="clarify",
        answer_markdown=question_text,
        clarify_question=question_text,
    )
    if state is not None:
        state.final_response = response
    return response


class AskUserTool(BaseTool):
    """Tool wrapper around `ask_user` returning a structured ToolResult."""

    name = "ask_user"
    description = "Đóng gói câu hỏi làm rõ (clarify_question) để tầng API/UI chờ người dùng trả lời."

    def run(
        self,
        clarify_question: str,
        state: AgentState | None = None,
        **_: Any,
    ) -> ToolResult:
        """Create a clarify FinalResponse and wrap it in ToolResult."""
        if not clarify_question or not clarify_question.strip():
            return ToolResult.fail(
                code="EMPTY_CLARIFY_QUESTION",
                message="Câu hỏi làm rõ không được để trống.",
                suggested_fix="Cung cấp một câu hỏi cụ thể để người dùng làm rõ yêu cầu.",
            )
        return ToolResult.success(data=ask_user(clarify_question=clarify_question, state=state))
