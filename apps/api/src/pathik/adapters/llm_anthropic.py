"""Anthropic binding for the language-model port."""

import json
from typing import Any

import anthropic
from pydantic import ValidationError

from pathik.application.llm import LlmError, LlmResult, Prompt, T


class AnthropicBackend:
    """Structured output through forced tool use, with the system prompt cached."""

    def __init__(
        self, api_key: str, models: dict[str, str], *, timeout: float = 30.0, max_tokens: int = 1024
    ) -> None:
        self._client = anthropic.AsyncAnthropic(api_key=api_key, timeout=timeout, max_retries=1)
        self._models = models
        self._max_tokens = max_tokens

    async def structured(
        self, prompt: Prompt, user: str, schema: type[T], *, role: str
    ) -> LlmResult[T]:
        model = self._models.get(role) or self._models["fast"]
        tool: dict[str, Any] = {
            "name": "respond",
            "description": "Return the answer in the required structure.",
            "input_schema": schema.model_json_schema(),
        }
        messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
        input_tokens = output_tokens = 0
        for attempt in range(2):
            response = await self._client.messages.create(  # type: ignore[call-overload]
                model=model,
                max_tokens=self._max_tokens,
                system=[
                    {
                        "type": "text",
                        "text": prompt.text,
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
                messages=messages,
                tools=[tool],
                tool_choice={"type": "tool", "name": "respond"},
            )
            input_tokens += response.usage.input_tokens
            output_tokens += response.usage.output_tokens
            block = next((b for b in response.content if b.type == "tool_use"), None)
            if block is None:
                raise LlmError("the model did not return structured output")
            try:
                return LlmResult(schema.model_validate(block.input), input_tokens, output_tokens)
            except ValidationError as error:
                if attempt == 1:
                    raise LlmError("the model's answer did not match the schema") from error
                messages = [
                    *messages,
                    {"role": "assistant", "content": response.content},
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "is_error": True,
                                "content": (
                                    "Invalid: "
                                    + json.dumps(error.errors(include_url=False), default=str)[:800]
                                ),
                            }
                        ],
                    },
                ]
        raise LlmError("unreachable")  # pragma: no cover
