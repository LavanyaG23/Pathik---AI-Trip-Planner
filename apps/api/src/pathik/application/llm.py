"""The language-model port for routing, structured language tasks, and direct general answers."""

import contextvars
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

from pathik.core.tracing import get_tracer

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: type[BaseModel]


class LlmToolCall(BaseModel):
    name: str
    arguments: dict[str, Any]


class LlmError(Exception):
    """The model could not produce a valid answer. Callers fall back to rules or templates."""


class LlmBudgetExhausted(LlmError):  # noqa: N818
    """The run used up its allowance of model calls."""


@dataclass(frozen=True)
class Prompt:
    name: str
    version: str
    text: str


@dataclass(frozen=True)
class LlmResult[M: BaseModel]:
    value: M
    input_tokens: int = 0
    output_tokens: int = 0


class LlmBackend(Protocol):
    async def structured(
        self, prompt: Prompt, user: str, schema: type[T], *, role: str
    ) -> LlmResult[T]:
        """One structured answer. One retry with the validation error is the backend's job."""
        ...

    async def select_tool(
        self, prompt: Prompt, user: str, tools: tuple[ToolSpec, ...], *, role: str
    ) -> LlmResult[LlmToolCall]:
        """Return one tool call chosen from the supplied allow-list."""
        ...


@dataclass
class LlmUsage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    prompt_versions: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "llm_calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
        }


# The usage of the run currently executing, set by the run manager around each graph call.
_usage: contextvars.ContextVar[LlmUsage | None] = contextvars.ContextVar("llm_usage", default=None)


def bind_usage(usage: LlmUsage) -> contextvars.Token[LlmUsage | None]:
    return _usage.set(usage)


def unbind_usage(token: contextvars.Token[LlmUsage | None]) -> None:
    _usage.reset(token)


class Llm:
    """Wraps a backend with the on/off switch, a per-run call budget and usage accounting."""

    def __init__(self, backend: LlmBackend | None, max_calls_per_run: int = 6) -> None:
        self._backend = backend
        self._max_calls = max_calls_per_run

    @property
    def available(self) -> bool:
        return self._backend is not None

    async def structured(
        self, prompt: Prompt, user: str, schema: type[T], *, role: str = "fast"
    ) -> T:
        if self._backend is None:
            raise LlmError("the language model is disabled")
        usage = _usage.get()
        if usage is not None and usage.calls >= self._max_calls:
            raise LlmBudgetExhausted("this run has used its model calls")
        try:
            with get_tracer().start_as_current_span(
                "llm.structured",
                attributes={
                    "gen_ai.system": "anthropic",
                    "pathik.prompt": prompt.name,
                    "pathik.prompt_version": prompt.version,
                    "pathik.llm_role": role,
                },
            ) as span:
                result = await self._backend.structured(prompt, user, schema, role=role)
                span.set_attribute("gen_ai.usage.input_tokens", result.input_tokens)
                span.set_attribute("gen_ai.usage.output_tokens", result.output_tokens)
        except LlmError:
            raise
        except Exception as error:  # a provider SDK failure must never break a run
            raise LlmError(f"{type(error).__name__}: {error}") from error
        if usage is not None:
            usage.calls += 1
            usage.input_tokens += result.input_tokens
            usage.output_tokens += result.output_tokens
            usage.prompt_versions[prompt.name] = prompt.version
        return result.value

    async def select_tool(
        self, prompt: Prompt, user: str, tools: tuple[ToolSpec, ...], *, role: str = "fast"
    ) -> LlmToolCall:
        if self._backend is None:
            raise LlmError("the language model is disabled")
        if not tools or any(not tool.name for tool in tools):
            raise ValueError("tool names must be non-empty and unique")
        if len({tool.name for tool in tools}) != len(tools):
            raise ValueError("tool names must be non-empty and unique")
        usage = _usage.get()
        if usage is not None and usage.calls >= self._max_calls:
            raise LlmBudgetExhausted("this run has used its model calls")
        try:
            with get_tracer().start_as_current_span(
                "llm.select_tool",
                attributes={
                    "gen_ai.system": "anthropic",
                    "pathik.prompt": prompt.name,
                    "pathik.prompt_version": prompt.version,
                    "pathik.llm_role": role,
                    "pathik.tool_count": len(tools),
                },
            ) as span:
                result = await self._backend.select_tool(prompt, user, tools, role=role)
                span.set_attribute("gen_ai.usage.input_tokens", result.input_tokens)
                span.set_attribute("gen_ai.usage.output_tokens", result.output_tokens)
        except LlmError:
            raise
        except Exception as error:
            raise LlmError(f"{type(error).__name__}: {error}") from error

        selected = next((tool for tool in tools if tool.name == result.value.name), None)
        if selected is None:
            raise LlmError("the model selected a tool that is not available")
        try:
            arguments = selected.input_schema.model_validate(result.value.arguments)
        except Exception as error:
            raise LlmError("the model returned invalid tool arguments") from error

        call = LlmToolCall(
            name=selected.name,
            arguments=arguments.model_dump(mode="json"),
        )
        if usage is not None:
            usage.calls += 1
            usage.input_tokens += result.input_tokens
            usage.output_tokens += result.output_tokens
            usage.prompt_versions[prompt.name] = prompt.version
        return call
