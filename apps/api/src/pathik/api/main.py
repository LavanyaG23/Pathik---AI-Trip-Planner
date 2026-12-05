from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from opentelemetry.sdk.trace.export import SpanExporter

from pathik.adapters.auth_jwt import TokenService
from pathik.adapters.checkpoints import open_checkpointer
from pathik.adapters.db.session import Database
from pathik.adapters.providers.live import LiveProviders
from pathik.adapters.ratelimit import MemoryRateLimiter, RedisRateLimiter
from pathik.api.errors import install_error_handlers
from pathik.api.middleware import RequestIdMiddleware
from pathik.api.ratelimit import RateLimitMiddleware
from pathik.api.routers import artifacts, chats, expenses, guides, health, itineraries, me, runs
from pathik.application.llm import Llm, LlmBackend
from pathik.application.ports import Providers
from pathik.application.ratelimit import RateLimiter, RateLimitService
from pathik.application.services.runs import RunManager
from pathik.core.config import Settings, get_settings
from pathik.core.logging import configure_logging, get_logger
from pathik.core.tracing import configure_tracing, instrument, shutdown_tracing


def build_llm(settings: Settings, backend: LlmBackend | None) -> Llm:
    """The language model, or a disabled one: every node has a rules or template fallback."""
    if backend is None and settings.llm_enabled and settings.anthropic_api_key:
        from pathik.adapters.llm_anthropic import AnthropicBackend

        backend = AnthropicBackend(
            settings.anthropic_api_key.get_secret_value(),
            {"fast": settings.model_fast, "planner": settings.model_planner},
            timeout=settings.llm_timeout_seconds,
        )
    return Llm(backend, settings.llm_max_calls_per_run)


def build_limits(settings: Settings, limiter: RateLimiter | None) -> RateLimitService:
    """Redis when configured (shared by every instance); otherwise counters in this process."""
    memory = MemoryRateLimiter()
    if limiter is None:
        if settings.redis_url:
            limiter = RedisRateLimiter.from_url(settings.redis_url)
        else:
            if settings.environment == "production":
                get_logger("pathik.ratelimit").warning(
                    "rate_limits_per_instance", reason="REDIS_URL is not set"
                )
            limiter = memory
    return RateLimitService(limiter, fallback=memory, enabled=settings.rate_limit_enabled)


def create_app(
    settings: Settings | None = None,
    providers: Providers | None = None,
    llm_backend: LlmBackend | None = None,
    limiter: RateLimiter | None = None,
    span_exporter: SpanExporter | None = None,
) -> FastAPI:
    """Build the application. Tests pass their own settings and providers; uvicorn uses ``app``."""
    settings = settings or get_settings()
    configure_logging(settings.log_level, json=settings.log_json)
    database = Database(settings.database_url)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if settings.auto_create_schema:
            await database.create_schema()
        live = None if providers is not None else LiveProviders(settings)
        async with AsyncExitStack() as stack:
            checkpointer = await open_checkpointer(settings, stack)
            manager = RunManager(
                database,
                providers or live,  # type: ignore[arg-type]
                settings,
                llm=build_llm(settings, llm_backend),
                checkpointer=checkpointer,
            )
            _app.state.runs = manager
            await manager.recover()
            yield
            await manager.shutdown()
        if live is not None:
            await live.aclose()
        await _app.state.limits.aclose()
        shutdown_tracing(_app)
        await database.dispose()

    app = FastAPI(title="Pathik API", version="0.2.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.db = database
    app.state.tokens = TokenService(settings)
    app.state.limits = build_limits(settings, limiter)

    # Added innermost first: CORS wraps everything (so a 429 is readable by the browser), and the
    # request id is set before the rate limiter answers.
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["authorization", "content-type", "idempotency-key", "x-request-id"],
        expose_headers=[
            "x-request-id",
            "retry-after",
            "idempotent-replay",
            "ratelimit-limit",
            "ratelimit-remaining",
            "ratelimit-reset",
        ],
    )
    install_error_handlers(app)
    tracing = configure_tracing(settings, exporter=span_exporter, simple=span_exporter is not None)
    if tracing is not None:
        instrument(app, database.engine, tracing)

    app.include_router(health.router)
    app.include_router(itineraries.router)
    app.include_router(me.router)
    app.include_router(me.authenticated)
    app.include_router(chats.router)
    app.include_router(expenses.router)
    app.include_router(runs.router)
    app.include_router(artifacts.router)
    app.include_router(guides.router)
    return app


app = create_app()
