from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    telegram_bot_token: str
    telegram_webhook_secret: str
    pedro_owner_chat_id: int

    # Public webhook URL. When empty, it's derived from coolify_url
    # (set automatically by Coolify) + the /api/webhook route.
    telegram_webhook_url: str = ""
    coolify_url: str = ""
    webhook_check_interval_seconds: int = 1800

    appwrite_endpoint: str = "https://cloud.appwrite.io/v1"
    appwrite_project_id: str
    appwrite_api_key: str
    appwrite_database_id: str = "pedro_prod"

    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    llm_timeout: float = 30.0

    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = 1536
    # Optional separate embedding endpoint. When set, embeddings are sent to
    # this OpenAI-compatible URL instead of the chat provider (useful when
    # the chat provider has no /embeddings endpoint, e.g. Groq).
    embedding_base_url: str = ""
    embedding_api_key: str = ""

    qdrant_url: str = ""
    qdrant_api_key: str = ""
    qdrant_collection: str = "pedro_memories"

    log_level: str = "INFO"
    app_env: str = "development"


@lru_cache
def get_settings() -> Settings:
    return Settings()
