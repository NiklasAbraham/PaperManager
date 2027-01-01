from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

# .env lives at the project root (one level above backend/)
_ENV_FILE = Path(__file__).parent.parent / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Every endpoint except login, logout, health and the API docs needs a valid session.
    # Only the test suite turns this off (tests/conftest.py).
    require_login: bool = True

    # Neo4j
    neo4j_uri: str = ""
    neo4j_user: str = "neo4j"
    neo4j_password: str = ""
    # Connection pool must be >= server_threadpool_size so threads never block
    # waiting for a DB connection under heavy upload/query load.
    neo4j_max_pool_size: int = 200

    # Size of the AnyIO threadpool that serves sync endpoints (incl. /auth/login
    # and the long-running /papers/upload pipeline). Must stay large enough that
    # a few slow uploads can never starve login of a worker thread.
    server_threadpool_size: int = 200

    # Google Drive
    google_client_id: str = ""
    google_client_secret: str = ""
    google_drive_folder_id: str = ""
    google_credentials_file: str = ""
    google_token_file: str = ""
    # Contents of token.json, for hosts without a persistent disk (Heroku).
    google_token_json: str = ""

    # Anthropic (personal)
    anthropic_api_key: str = ""

    # Anthropic (work / Foundry enterprise gateway)
    anthropic_work_api_key: str = ""
    anthropic_work_base_url: str = ""

    # Claude Code on a Claude subscription (services/claude_code_chat.py).
    # Comma-separated usernames allowed to pick the "claude-code" model; empty
    # disables it. A subscription is personal — list only its owner.
    claude_code_users: str = ""
    # Long-lived token from `claude setup-token`; unset falls back to ~/.claude login.
    claude_code_oauth_token: str = ""

    # App
    backend_port: int = 8000
    frontend_url: str = "http://localhost:5173"
    jwt_secret_key: str = ""
    trusted_hosts: str = "localhost,127.0.0.1"
    trust_proxy_headers: bool = False

    # API hardening
    rate_limit_enabled: bool = True
    rate_limit_default_requests: int = 120
    rate_limit_default_window_seconds: int = 60
    rate_limit_auth_requests: int = 10
    rate_limit_auth_window_seconds: int = 60
    rate_limit_exempt_paths: str = "/docs,/redoc,/openapi.json"
    rate_limit_auth_paths: str = "/auth/login,/auth/register,/auth/admin/create-user"

    # OpenAI (optional): used for the fast tasks when no LiteLLM proxy is set.
    openai_api_key: str = ""

    # Which provider runs the fast tasks (summaries, topics, claims, concept map, the
    # "fast model" chat option): "auto", "litellm", "anthropic" or "openai".
    # "auto" takes the first one configured, in that order (services/litellm_client.py).
    ai_provider: str = "auto"
    # Model for the fast tasks; empty = the provider's default (Haiku, GPT-5 mini, LITELLM_MODEL).
    fast_model: str = ""
    # When the LiteLLM proxy fails (down, 502, timeout), retry the fast task on Claude Haiku
    # if ANTHROPIC_API_KEY is set. Has no effect without that key.
    ai_fallback: bool = True

    # Look: accent colour as a hex value or a preset name (violet, blue, teal, green, amber, rose, slate).
    ui_accent: str = "violet"

    # Where PDFs and figure images go: "auto" (Drive when it is configured, else local),
    # "drive" or "local". Local files live in LOCAL_STORAGE_DIR (a Docker volume).
    storage_backend: str = "auto"
    local_storage_dir: str = "/app/data/files"

    # LiteLLM proxy (replaces local Ollama)
    litellm_endpoint: str = ""
    litellm_api_key: str = ""
    litellm_model: str = "google/gemma-4-26b-a4b-it"
    # The model behind the proxy answers one call at a time, and the proxy keeps a call in line after its caller has given up.
    # So: one call at a time, patience, and no second attempt on top of a waiting first one (31 Dec 2026: 20 s and two retries
    # filled the line with dead calls, 827 of 830 tasks went to the paid fallback and other users of the model waited 100 min).
    litellm_timeout: float = 240.0  # seconds for one call, its wait at the server included
    litellm_parallel: int = 1       # calls at once from this process; with two, the second spends its timeout waiting for the first
    # Empty = embeddings disabled. The proxy currently exposes no embedding
    # model (nomic-embed-text 404s), so calling it just wastes ~1s per upload
    # and logs an error. Set to a valid model id to re-enable.
    litellm_embed_model: str = ""
    # Map new project papers into the project concept map with Gemma in the background.
    concept_map_auto: bool = True

    # Optional Semantic Scholar API key: raises the shared anonymous rate limit
    # that otherwise 429s reference lookups during bulk imports.
    semantic_scholar_api_key: str = ""

    # Docling: "local" (in-process, needs docling package) or "on_demand" (GPU via Inference Manager)
    docling_mode: str = "local"
    inference_manager_url: str = ""
    docling_remote_host: str = ""
    docling_host_port: int = 8004
    docling_ready_timeout: int = 600
    docling_serve_url: str = ""  # optional always-on docling-serve (skips spin-up)
    # Docling rendering scale used to generate page and picture images.
    # Roughly, images_scale=2.0 corresponds to ~144 DPI in our pipeline.
    docling_images_scale: float = 2.0

    # SSL — set SSL_VERIFY=false or point SSL_CA_BUNDLE to corporate CA cert
    ssl_verify: bool = True
    ssl_ca_bundle: str = ""  # path to .pem file, e.g. /etc/ssl/certs/corporate.pem

    # Token ledger (services/usage, .specs/013_tokens.md): every LLM call with tokens and list-price cost.
    usage_ledger_enabled: bool = True
    usage_db_path: str = ""  # empty = backend/data/usage.sqlite
    usage_litellm_free: bool = True  # LiteLLM runs on own hardware: cost 0
    usage_prices_file: str = ""  # optional JSON {"model-prefix": [input, output, cache_write, cache_read]} per MTok

    # Reports (services/reports, .specs/014_reports.md)
    reports_max_parallel: int = 2
    reports_claude_model: str = "claude-sonnet-4-6"
    reports_evidence_chars: int = 0  # evidence budget per section; 0 = by provider

    # Inkling-2-Mini, the model on the own GPU server behind LiteLLM (services/reports/llm.py, .specs/025_inkling_model.md):
    # a model choice for wikis and reports that never falls back to a paid provider. Switchable at runtime from the wiki page.
    inkling_enabled: bool = False  # the default of the switch (off: a server without that model offers nothing); an admin's choice on the page overrides it
    inkling_model: str = "thinkingmachines/inkling-2-mini"  # the id LiteLLM serves it under
    inkling_timeout: float = 300.0  # seconds per attempt: a normal call takes under a minute, but the GPU serves one request at a time
    inkling_attempts: int = 5  # tries per call when the server does not answer (a hung call killed a 6-hour wiki build on 9 Dec 2026, a restart of the GPU server a second one on 14 Dec)
    inkling_backoff: float = 20.0  # seconds before the second attempt; 40, 60, 60 after

    # Project wikis (services/wiki, .specs/024_project_wiki.md): keep built wikis up to date in the background.
    wiki_auto: bool = True

    # Suggestions (.specs/015_suggestions.md): the knowledge chat may propose an improvement.
    suggestions_from_chat: bool = True

    # System health page (.specs/016_health.md): version shown when the repository is not mounted.
    git_sha: str = ""
    app_version: str = ""

    # Default user setup
    default_user_name: str = "niklas"
    default_user_password: str = ""


settings = Settings()
