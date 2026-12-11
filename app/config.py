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

    # Accounts. The first person to open a fresh instance creates the first
    # account at /setup. After that, new accounts come from invite links, unless
    # ALLOW_SIGNUP=true (for a hosted instance with open sign-up).
    allow_signup: bool = False
    # If set, /setup asks for this value too, so nobody else can claim a fresh
    # instance that is already on the internet.
    setup_token: SecretStr | None = None
    # A login lasts at most SESSION_DAYS from sign-in, and ends sooner after
    # SESSION_IDLE_MINUTES without any request (0 turns the idle sign-out off).
    session_days: int = 30
    session_idle_minutes: int = 120
    # Session cookie "Secure" flag. Unset = on when the request came over https.
    cookie_secure: bool | None = None
    # Public URL, e.g. https://research.example.com. Used for invite links and
    # to check the Origin of form posts. Unset = taken from the request.
    base_url: str | None = None

    @field_validator("secret_key", "ai_api_key", "ai_model", "setup_token", "base_url", "cookie_secure", mode="before")
    @classmethod
    def _blank_is_unset(cls, v):
        # docker-compose passes unset variables as empty strings.
        return None if isinstance(v, str) and not v.strip() else v


@lru_cache
def get_settings() -> Settings:
    return Settings()
