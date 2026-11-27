"""Application settings, loaded from environment variables / backend/.env."""
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_DIR = BACKEND_DIR.parent
DATA_DIR = BACKEND_DIR / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    # --- Provider selection ---
    ai_provider: Literal["openai", "gemini"] = "openai"

    # --- OpenAI ---
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-5.4-mini"
    openai_image_model: str = "gpt-image-2"
    # Optional: point the SDK at a compatible endpoint (proxies, local test servers).
    openai_base_url: str | None = None
    openai_max_retries: int = 1

    # --- Google Gemini ---
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.1-flash-lite"
    # Tried in order when the main model is overloaded, timing out, retired or over quota.
    gemini_fallback_models: str = "gemini-3.8-flash"
    # Time limit for every model except the last one in the chain, so a hanging model
    # hands over to the fallback quickly. The last model gets the full ai_timeout_seconds.
    gemini_fallback_after_seconds: float = 20.0
    gemini_image_model: str = "gemini-3.1-flash-image"

    # --- Shared AI settings ---
    ai_timeout_seconds: float = 60.0
    max_output_tokens: int = 8000  # includes reasoning/thinking tokens on models that use them

    # --- Images ---
    image_generation_enabled: bool = True
    image_size: str = "1024x1024"  # OpenAI only; Gemini images use a 1:1 aspect ratio
    images_dir: Path = DATA_DIR / "images"

    # --- Storage ---
    database_url: str = f"sqlite:///{(DATA_DIR / 'postcraft.db').as_posix()}"

    # --- HTTP ---
    cors_origins: str = "http://localhost:8000,http://127.0.0.1:8000"
    rate_limit_per_minute: int = 20
    image_rate_limit_per_minute: int = 5
    serve_frontend: bool = True
    frontend_dir: Path = PROJECT_DIR / "frontend"
    log_level: str = "INFO"

    @field_validator("openai_api_key", "gemini_api_key", mode="before")
    @classmethod
    def _blank_key_is_none(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        return v

    @field_validator("openai_base_url", mode="before")
    @classmethod
    def _blank_url_is_none(cls, v):
        return v or None

    @field_validator("ai_provider", mode="before")
    @classmethod
    def _provider_lower(cls, v):
        return v.strip().lower() if isinstance(v, str) and v.strip() else "openai"

    # ----- derived values for the active provider -----
    @property
    def provider_name(self) -> str:
        return "Gemini" if self.ai_provider == "gemini" else "OpenAI"

    @property
    def api_key_env(self) -> str:
        return "GEMINI_API_KEY" if self.ai_provider == "gemini" else "OPENAI_API_KEY"

    @property
    def active_api_key(self) -> SecretStr | None:
        return self.gemini_api_key if self.ai_provider == "gemini" else self.openai_api_key

    @property
    def text_model(self) -> str:
        return self.gemini_model if self.ai_provider == "gemini" else self.openai_model

    @property
    def image_model(self) -> str:
        return self.gemini_image_model if self.ai_provider == "gemini" else self.openai_image_model

    @property
    def ai_configured(self) -> bool:
        return self.active_api_key is not None

    @property
    def image_configured(self) -> bool:
        return self.ai_configured and self.image_generation_enabled

    @property
    def gemini_model_chain(self) -> list[str]:
        extra = [m.strip() for m in self.gemini_fallback_models.split(",") if m.strip()]
        return list(dict.fromkeys([self.gemini_model, *extra]))

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
