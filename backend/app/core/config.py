from functools import lru_cache
from decimal import Decimal
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration, loaded from environment variables / .env."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "AgentSphere Workflows"
    environment: str = "development"

    # Admin/owner connection: used for Alembic migrations and the seed
    # script, which need to create roles/policies and own the schema.
    database_url: str = (
        "postgresql+asyncpg://agentsphere:agentsphere@localhost:5432/agentsphere"
    )
    # Runtime connection: used by the FastAPI app itself. Must point at the
    # restricted `agentsphere_app` role (NOSUPERUSER, NOBYPASSRLS) created by
    # the row-level-security migration, so RLS policies are always enforced
    # for application traffic — never the schema-owning admin role.
    app_database_url: str = (
        "postgresql+asyncpg://agentsphere_app:agentsphere_app@localhost:5432/agentsphere"
    )

    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_timeout: int = 30
    db_pool_recycle: int = 1800

    # Password for the dedicated application database role. Only consumed
    # by the RLS migration (to CREATE ROLE) — never hardcoded in SQL.
    app_db_password: str = "agentsphere_app"

    redis_url: str = "redis://localhost:6379/0"

    # Shared secret used to sign/verify auth JWTs. In production this must be
    # replaced by proper asymmetric key verification against the identity
    # provider (Entra ID / Auth0 / etc.) — never trust tenant claims from an
    # unverified or client-supplied source.
    jwt_secret: str = "dev-only-secret-change-me"
    jwt_algorithm: str = "HS256"
    # Optional: when set, access tokens include/require these claims. Left
    # unset by default since there's no external IdP yet (see note above).
    jwt_issuer: str | None = None
    jwt_audience: str | None = None

    # --- Milestone 4: authentication & authorization ---
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 30

    # Login/registration brute-force mitigation. In-process, per-worker
    # sliding window (see app/core/rate_limit.py) -- "where feasible"
    # without introducing a distributed Redis-backed limiter this
    # milestone. Settings exist so a future milestone can swap the
    # in-memory store for Redis without changing call sites.
    rate_limit_login_max_attempts: int = 5
    rate_limit_login_window_seconds: int = 300
    rate_limit_register_max_attempts: int = 3
    rate_limit_register_window_seconds: int = 3600

    # --- Milestone 4.1: membership invitations ---
    invitation_expire_days: int = 7

    cors_allow_origins: list[str] = ["http://localhost:5173"]

    # --- Workflow execution engine (Milestone 3) ---
    # Which provider the ai_agent node calls. "openai" talks to the real
    # OpenAI API; "ollama" talks to a local Ollama server via its
    # OpenAI-compatible endpoint (no API key / network egress required —
    # useful for local dev without an OpenAI account).
    llm_provider: Literal["openai", "ollama"] = "openai"

    # Never logged or returned in any API response (see app/engine/node_executors/ai_agent.py).
    openai_api_key: str | None = None
    openai_default_model: str = "gpt-4o-mini"

    # Ollama doesn't require a real API key, but the OpenAI-compatible
    # client still requires a non-empty string to be passed.
    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_api_key: str = "ollama"
    ollama_default_model: str = "llama3.2:1b"

    ai_agent_timeout_seconds: int = 30
    # Reasonable upper bound on execution `input_data` payload size, to
    # avoid unbounded memory/storage use from a single request.
    workflow_execution_max_input_bytes: int = 100_000

    # --- Milestone 8: background workflow workers ---
    workflow_queue_name: str = "arq:queue"
    workflow_worker_concurrency: int = 4
    workflow_retry_max_attempts: int = 3
    workflow_retry_backoff_seconds: int = 5
    workflow_retry_backoff_max_seconds: int = 300
    workflow_execution_timeout_seconds: int = 120
    workflow_stale_running_timeout_seconds: int = 600

    # --- Milestone 9: execution monitoring / cost estimation ---
    # Optional per-1k token pricing for rough cost estimates. Leave unset
    # to disable cost estimation in monitoring responses.
    openai_input_cost_per_1k_tokens: Decimal | None = None
    openai_output_cost_per_1k_tokens: Decimal | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
