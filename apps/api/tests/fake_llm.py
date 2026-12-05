"""A scripted language model for tests: answers come from callables keyed by schema."""

from collections.abc import Callable
from typing import Any

from pathik.application.llm import LlmError, LlmResult, Prompt, T
from pydantic import BaseModel

Handler = Callable[[str], BaseModel]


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
