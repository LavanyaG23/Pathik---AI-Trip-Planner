import time
from collections.abc import Iterator
from typing import Any

import pytest
from conftest import auth
from fake_llm import FakeLlm
from fake_providers import FakeProviders
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pathik.api.main import create_app
from pathik.application.llm import Llm, Prompt
from pathik.core import tracing
from pathik.core.config import Settings
from pathik.core.logging import add_trace_ids
from pydantic import BaseModel, SecretStr

PLAN = "Plan a trip from Raipur to Varanasi by road for 7 days and include must visit stops"


class Answer(BaseModel):
    text: str


@pytest.fixture
def spans() -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    yield exporter
    tracing.reset_tracing()


@pytest.fixture
def traced_api(tmp_path: Any, spans: InMemorySpanExporter) -> Iterator[TestClient]:
    settings = Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'traced.db'}",
        log_level="WARNING",
        guest_jwt_secret=SecretStr("test-guest-secret-0123456789-0123456789"),
        stream_delay_seconds=0,
        rate_limit_enabled=False,
    )
    with TestClient(create_app(settings, FakeProviders(), span_exporter=spans)) as client:
        yield client


def finished(spans: InMemorySpanExporter) -> dict[str, list[Any]]:
    grouped: dict[str, list[Any]] = {}
    for span in spans.get_finished_spans():
        grouped.setdefault(span.name, []).append(span)
    return grouped


def test_a_planning_run_is_traced_from_request_to_graph_nodes(
    traced_api: TestClient, spans: InMemorySpanExporter
) -> None:
    body = traced_api.post("/v1/auth/guest").json()
    headers = auth(body["access_token"])
    chat_id = traced_api.post("/v1/chats", headers=headers).json()["id"]
    started = traced_api.post(
        f"/v1/chats/{chat_id}/messages",
        json={"text": PLAN},
        headers={**headers, "x-request-id": "req-trace-1"},
    ).json()
    run_url = f"/v1/chats/{chat_id}/runs/{started['run_id']}"
    for _ in range(100):
        if traced_api.get(run_url, headers=headers).json()["status"] != "running":
            break
        time.sleep(0.1)
    time.sleep(0.2)

    by_name = finished(spans)
    run = by_name["pathik.run"][0]
    assert run.attributes["pathik.run_id"] == started["run_id"]
    assert run.attributes["pathik.run_status"] == "completed"
    assert {"graph.intake", "graph.plan_trip", "graph.respond"} <= set(by_name)

    request_spans = [
        s
        for s in spans.get_finished_spans()
        if (s.attributes or {}).get("pathik.request_id") == "req-trace-1"
    ]
    assert request_spans, "the request span carries the request id"
    # The run belongs to the same trace as the request that started it.
    assert run.context.trace_id == request_spans[0].context.trace_id


async def test_model_calls_record_prompt_version_and_tokens(
    tmp_path: Any, spans: InMemorySpanExporter
) -> None:
    settings = Settings(environment="test", database_url="sqlite+aiosqlite:///:memory:")
    tracing.configure_tracing(settings, exporter=spans, simple=True)
    llm = Llm(FakeLlm({Answer: lambda _user: Answer(text="ok")}))
    await llm.structured(Prompt("narrate", "v3", "system"), "user", Answer, role="fast")

    (span,) = finished(spans)["llm.structured"]
    assert span.attributes["pathik.prompt"] == "narrate"
    assert span.attributes["pathik.prompt_version"] == "v3"
    assert span.attributes["gen_ai.usage.input_tokens"] == 100
    assert span.attributes["gen_ai.usage.output_tokens"] == 20


async def test_log_lines_carry_the_active_trace_id(spans: InMemorySpanExporter) -> None:
    settings = Settings(environment="test", database_url="sqlite+aiosqlite:///:memory:")
    tracing.configure_tracing(settings, exporter=spans, simple=True)
    assert "trace_id" not in add_trace_ids(None, "info", {"event": "outside"})
    with tracing.get_tracer().start_as_current_span("work") as span:
        line = add_trace_ids(None, "info", {"event": "inside"})
    assert line["trace_id"] == f"{span.get_span_context().trace_id:032x}"
    assert len(line["span_id"]) == 16


def test_tracing_stays_off_without_an_exporter() -> None:
    settings = Settings(environment="test", database_url="sqlite+aiosqlite:///:memory:")
    assert tracing.configure_tracing(settings) is None
    with tracing.get_tracer().start_as_current_span("noop") as span:
        assert not span.get_span_context().is_valid


def test_otlp_endpoint_and_headers_are_read_from_settings() -> None:
    settings = Settings(
        environment="test",
        database_url="sqlite+aiosqlite:///:memory:",
        otel_exporter_otlp_endpoint="https://otlp.example.test/",
        otel_exporter_otlp_headers=SecretStr("authorization=Basic abc, x-team = pathik"),
    )
    exporter = tracing._exporter(settings)
    assert exporter is not None
    assert exporter._endpoint == "https://otlp.example.test/v1/traces"  # type: ignore[attr-defined]
    assert tracing._headers("authorization=Basic abc, x-team = pathik") == {
        "authorization": "Basic abc",
        "x-team": "pathik",
    }
