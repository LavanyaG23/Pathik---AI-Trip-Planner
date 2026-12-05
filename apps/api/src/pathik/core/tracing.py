"""Tracing with OpenTelemetry.

Spans are always cheap to create. They only go anywhere when ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set
(or ``OTEL_TRACES_CONSOLE=true`` for local debugging). The provider is kept here rather than set
globally, so tests and several app instances in one process do not fight over it.
"""

import functools
from collections.abc import Awaitable, Callable
from typing import Any, ParamSpec, TypeVar

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
)
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import Tracer

from pathik.core.config import Settings

P = ParamSpec("P")
R = TypeVar("R")

_provider: TracerProvider | None = None


def get_tracer() -> Tracer:
    return _provider.get_tracer("pathik") if _provider else trace.get_tracer("pathik")


def current_ids() -> tuple[str, str] | None:
    """The trace and span id of the active span, as hex, for log correlation."""
    context = trace.get_current_span().get_span_context()
    if not context.is_valid:
        return None
    return f"{context.trace_id:032x}", f"{context.span_id:016x}"


def _headers(raw: str | None) -> dict[str, str]:
    pairs = (item.partition("=") for item in (raw or "").split(",") if "=" in item)
    return {key.strip(): value.strip() for key, _, value in pairs}


def _exporter(settings: Settings) -> SpanExporter | None:
    if settings.otel_exporter_otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        headers = settings.otel_exporter_otlp_headers
        return OTLPSpanExporter(
            endpoint=settings.otel_exporter_otlp_endpoint.rstrip("/") + "/v1/traces",
            headers=_headers(headers.get_secret_value() if headers else None),
        )
    if settings.otel_traces_console:
        return ConsoleSpanExporter()
    return None


def configure_tracing(
    settings: Settings, *, exporter: SpanExporter | None = None, simple: bool = False
) -> TracerProvider | None:
    """Start tracing if an exporter is configured (or one is passed, as tests do)."""
    global _provider
    exporter = exporter or _exporter(settings)
    if exporter is None:
        return None
    provider = TracerProvider(
        resource=Resource.create(
            {
                "service.name": settings.otel_service_name,
                "deployment.environment": settings.environment,
            }
        ),
        sampler=ParentBased(TraceIdRatioBased(settings.otel_sample_ratio)),
    )
    provider.add_span_processor(
        SimpleSpanProcessor(exporter) if simple else BatchSpanProcessor(exporter)
    )
    _provider = provider
    return provider


def instrument(app: Any, engine: Any, provider: TracerProvider) -> None:
    """Automatic spans for requests, outgoing HTTP and SQL."""
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

    FastAPIInstrumentor.instrument_app(
        app, tracer_provider=provider, excluded_urls="healthz,readyz"
    )
    HTTPXClientInstrumentor().instrument(tracer_provider=provider)
    SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine, tracer_provider=provider)


def reset_tracing() -> None:
    """Flush what is queued and drop the provider."""
    global _provider
    if _provider is not None:
        _provider.shutdown()
        _provider = None


def shutdown_tracing(app: Any) -> None:
    """Flush, and detach the automatic instrumentation so the next app starts clean."""
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

    if _provider is None:
        return
    FastAPIInstrumentor.uninstrument_app(app)
    HTTPXClientInstrumentor().uninstrument()
    SQLAlchemyInstrumentor().uninstrument()
    reset_tracing()


def traced_node(
    name: str,
) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    """A span around one graph node. A pause for the user's answer is not an error."""

    def decorate(function: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @functools.wraps(function)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            with get_tracer().start_as_current_span(
                f"graph.{name}",
                attributes={"pathik.node": name},
                record_exception=False,
                set_status_on_exception=False,
            ):
                return await function(*args, **kwargs)

        return wrapper

    return decorate
