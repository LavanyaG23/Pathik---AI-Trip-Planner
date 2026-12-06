from functools import lru_cache
from typing import Literal, Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_GUEST_SECRET = "dev-only-guest-secret-change-me-0123456789"


class Settings(BaseSettings):
    """Runtime configuration. Everything comes from the environment (or a local .env file)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    log_json: bool = False

    database_url: str = "sqlite+aiosqlite:///./pathik-dev.db"
    # Create tables on startup. Convenient for development and tests; production uses Alembic.
    auto_create_schema: bool = True

    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    guest_jwt_secret: SecretStr = SecretStr(DEV_GUEST_SECRET)
    guest_token_days: int = 30

    # Member tokens come from an external identity provider.
    auth_issuer: str | None = None
    auth_audience: str | None = None
    auth_jwks_url: str | None = None
    auth_public_key: str | None = None

    max_message_chars: int = 4000
    max_expenses_per_chat: int = 1000

    # Rate limiting. Redis keeps the counters shared between API instances; without it each
    # instance counts on its own, which is fine for one process.
    redis_url: str | None = None
    rate_limit_enabled: bool = True
    rate_limit_ip_per_minute: int = 300
    rate_limit_user_per_minute: int = 120
    rate_limit_messages_per_minute: int = 10
    rate_limit_messages_per_day: int = 300
    rate_limit_guest_signups_per_hour: int = 20
    rate_limit_guide_reports_per_day: int = 30
    # How many reverse proxies sit in front of the API. 0 trusts no X-Forwarded-For header.
    trusted_proxy_hops: int = 0

    # Tracing. Spans are always created; they are exported only when an OTLP endpoint is set.
    otel_exporter_otlp_endpoint: str | None = None
    otel_exporter_otlp_headers: SecretStr | None = None
    otel_service_name: str = "pathik-api"
    otel_traces_console: bool = False
    otel_sample_ratio: float = 1.0

    # Public geo services. Each asks clients to identify themselves; set a real contact in
    # production (see the Nominatim and Wikimedia usage policies).
    provider_user_agent: str = "PathikTripPlanner/0.1 (open-source trip planning)"
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    osrm_url: str = "https://router.project-osrm.org"
    wikipedia_url: str = "https://en.wikipedia.org/w/api.php"
    wikivoyage_url: str = "https://en.wikivoyage.org/w/api.php"
    overpass_url: str = "https://overpass-api.de/api/interpreter"
    wikidata_sparql_url: str = "https://query.wikidata.org/sparql"
    provider_timeout_seconds: float = 25.0
    # Trust the operating system's certificate store, for networks that inspect HTTPS traffic.
    provider_system_certs: bool = False
    # Runs that stop heartbeating for this long are marked failed by the recovery sweeper.
    run_stale_seconds: int = 60
    # A short pause between streamed lines of a reply, so the UI reads like a conversation.
    stream_delay_seconds: float = 0.03

    # Language model. Everything works without it: nodes fall back to rules and templates.
    anthropic_api_key: SecretStr | None = None
    llm_enabled: bool = True
    model_fast: str = "claude-haiku-4-5"
    model_planner: str = "claude-haiku-4-5"
    llm_timeout_seconds: float = 30.0
    llm_max_calls_per_run: int = 6
    # Where LangGraph keeps checkpoints: "memory", "sqlite" or "postgres" (empty: by DATABASE_URL).
    checkpointer: str = ""
    # How many times the planner may be asked to fix a plan that fails validation.
    max_replans: int = 2

    @model_validator(mode="after")
    def production_needs_real_secret(self) -> Self:
        if (
            self.environment == "production"
            and self.guest_jwt_secret.get_secret_value() == DEV_GUEST_SECRET
        ):
            raise ValueError("GUEST_JWT_SECRET must be set in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
