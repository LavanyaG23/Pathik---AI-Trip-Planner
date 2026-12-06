"""A scripted language model for tests: answers come from callables keyed by schema."""

from collections.abc import Callable
from typing import Any, Literal

from pathik.application.language import IntentOut
from pathik.application.llm import (
    LlmError,
    LlmResult,
    LlmToolCall,
    Prompt,
    T,
    ToolSpec,
)
from pydantic import BaseModel

Handler = Callable[[str], BaseModel]


class ScriptedAction(BaseModel):
    intent: Literal["plan_trip", "log_expense", "guide_question", "other", "answer"]
    answer: str | None = None


class FakeLlm:
    def __init__(self, handlers: dict[type[BaseModel], Handler] | None = None) -> None:
        self.handlers = handlers or {}
        self.calls: list[tuple[str, str]] = []  # (prompt name, user text)

    async def structured(
        self, prompt: Prompt, user: str, schema: type[T], *, role: str
    ) -> LlmResult[T]:
        self.calls.append((prompt.name, user))
        handler = self.handlers.get(schema)
        if handler is None:
            raise LlmError("no scripted answer")
        value: Any = handler(user)
        return LlmResult(
            schema.model_validate(value.model_dump()), input_tokens=100, output_tokens=20
        )

    async def select_tool(
        self, prompt: Prompt, user: str, tools: tuple[ToolSpec, ...], *, role: str
    ) -> LlmResult[LlmToolCall]:
        self.calls.append((prompt.name, user))
        handler = self.handlers.get(ScriptedAction) or self.handlers.get(IntentOut)
        if handler is None:
            raise LlmError("no scripted tool selection")
        selection = handler(user)
        if isinstance(selection, ScriptedAction):
            tool_name = selection.intent
            arguments = (
                {"answer": selection.answer}
                if selection.intent == "answer" and selection.answer is not None
                else {}
            )
        elif isinstance(selection, IntentOut):
            tool_name = selection.intent
            arguments = {}
        else:
            raise LlmError("the scripted intent handler returned an invalid answer")
        tool = next((candidate for candidate in tools if candidate.name == tool_name), None)
        if tool is None:
            raise LlmError("scripted action is not an available tool")
        return LlmResult(
            LlmToolCall(name=tool.name, arguments=arguments), input_tokens=100, output_tokens=20
        )
