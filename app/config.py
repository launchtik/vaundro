from functools import lru_cache

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Vaundro"
    database_url: str = "postgresql+psycopg://app:app@localhost:5432/app"

    # Encrypts API keys that workspaces save in the database. Without it,
    # workspaces cannot save keys (AI_API_KEY still works).
    secret_key: SecretStr | None = None

    # AI on your own key. A workspace's saved key wins over these.
    ai_provider: str = "anthropic"          # anthropic | fake (fake: offline, for tests and demos)
    ai_api_key: SecretStr | None = None     # falls back to ANTHROPIC_API_KEY for the anthropic provider
    ai_model: str | None = None             # default per provider (anthropic: claude-opus-5-5)
    ai_effort: str = "medium"               # low | medium | high | xhigh | max
    # Upper limit on interview text sent in one AI request. Bigger projects get a
    # clear error (themes, summaries) or a narrowed, disclosed search (Q&A),
    # never silent truncation.
    ai_max_input_chars: int = 400_000

    @field_validator("secret_key", "ai_api_key", "ai_model", mode="before")
    @classmethod
    def _blank_is_unset(cls, v):
        # docker-compose passes unset variables as empty strings.
        return None if isinstance(v, str) and not v.strip() else v


@lru_cache
def get_settings() -> Settings:
    return Settings()
