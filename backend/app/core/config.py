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


    # --- Milestone 14: workspaces, plans, usage ---
    # Plan assumed for workspaces that have no subscription row (legacy rows /
    # direct inserts). New workspaces get `default_plan_key` explicitly.
    legacy_default_plan: str = "enterprise"
    default_plan_key: str = "free"
    # Owners may switch plans themselves only while no billing provider exists.
    plan_self_service: bool = True
    quota_reservation_ttl_seconds: int = 86_400
    quota_lease_ttl_seconds: int = 900
    quota_slot_retry_seconds: int = 10
    embedding_cost_per_1k_tokens: Decimal | None = None

    # --- Milestone 13: knowledge base & RAG ---
    # Embeddings: "openai" or "ollama" (both speak the OpenAI /embeddings API).
    # The vector column is created with `embedding_dimensions` dimensions; the
    # configured value MUST equal the column dimension (checked before use).
    embedding_provider: Literal["openai", "ollama"] = "openai"
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 768
    embedding_batch_size: int = 64
    embedding_timeout_seconds: int = 30
    embedding_max_retries: int = 4
    embedding_base_url: str | None = None  # defaults per provider
    ollama_embedding_model: str = "nomic-embed-text"
    # Task prefixes for models trained with them (None = model default, "" = none).
    embedding_document_prefix: str | None = None
    embedding_query_prefix: str | None = None
    kb_max_file_bytes: int = 20 * 1024 * 1024
    kb_max_documents_per_kb: int = 500
    kb_max_storage_bytes_per_tenant: int = 1024 * 1024 * 1024
    kb_max_pdf_pages: int = 500
    kb_max_extracted_chars: int = 5_000_000
    kb_max_chunks_per_document: int = 5000
    kb_parse_timeout_seconds: int = 60
    kb_default_chunk_size: int = 1000
    kb_default_chunk_overlap: int = 150
    kb_max_docx_uncompressed_bytes: int = 100 * 1024 * 1024
    kb_stranded_pending_seconds: int = 120
    kb_stale_processing_seconds: int = 900
    kb_max_processing_attempts: int = 3
    kb_search_max_top_k: int = 20

    # --- Milestone 12: tools & integrations ---
    # Comma-separated Fernet keys, newest first (older keys only decrypt, so
    # keys can be rotated). Required outside development; in development a key
    # is derived from `jwt_secret`. Keys never live in the database.
    integration_encryption_keys: str | None = None
    # Public base URL used to build OAuth redirect URIs (local dev only here).
    oauth_redirect_base_url: str = "http://localhost:5173"
    oauth_state_ttl_seconds: int = 600
    github_oauth_client_id: str | None = None
    github_oauth_client_secret: str | None = None
    slack_oauth_client_id: str | None = None
    slack_oauth_client_secret: str | None = None
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: str | None = None
    # Tool runtime limits.
    tool_default_timeout_seconds: int = 20
    tool_max_timeout_seconds: int = 60
    tool_max_response_bytes: int = 1_048_576
    tool_max_result_chars_to_llm: int = 12_000
    tool_max_calls_per_agent_run: int = 10
    tool_hard_max_calls_per_agent_run: int = 25
    tool_rate_limit_per_minute: int = 120
    tool_loop_max_seconds: int = 300
    tool_http_max_redirects: int = 3
    # DEV/TEST ONLY: lets the generic HTTP tool reach private addresses. Never
    # honoured when ENVIRONMENT is not "development"/"test".
    tool_http_allow_private_networks: bool = False
    tool_http_allowed_ports: str = "80,443"
    smtp_default_timeout_seconds: int = 15

    # --- Milestone 10: triggers & automation ---
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt webhook secrets
    # at rest. Required outside development; in development a key is
    # derived from `jwt_secret` so local setups work without extra config.
    trigger_secret_encryption_key: str | None = None
    scheduler_poll_interval_seconds: int = 10
    scheduler_batch_size: int = 50
    # A due run older than this is skipped (recorded as `skipped_misfire`)
    # instead of firing late; missed recurring slots are coalesced.
    scheduler_misfire_grace_seconds: int = 3600
    scheduler_min_interval_seconds: int = 60
    scheduler_auto_pause_after_failures: int = 5
    scheduler_stranded_execution_seconds: int = 60
    trigger_max_per_workflow: int = 20
    trigger_max_active_executions_per_workflow: int = 50
    webhook_max_body_bytes: int = 262_144
    webhook_rate_limit_per_minute: int = 60
    webhook_signature_tolerance_seconds: int = 300
    webhook_secret_rotation_grace_seconds: int = 3600
    webhook_rate_limit_backend: Literal["redis", "memory"] = "redis"
    event_trigger_max_depth: int = 3

    # --- Milestone 11: human approval ---
    approval_expiring_soon_seconds: int = 3600
    approval_max_context_bytes: int = 50_000
    approval_max_comment_chars: int = 5_000
    notification_batch_size: int = 100
    notification_max_attempts: int = 5


@lru_cache
def get_settings() -> Settings:
    return Settings()
