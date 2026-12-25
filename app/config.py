from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Telegram
    bot_token: str = Field(..., description="Telegram Bot API token from @BotFather")
    admin_ids: list[int] = Field(
        default_factory=list,
        description="Comma-separated or JSON list of allowed Telegram user IDs",
    )

    # Database
    database_path: Path = Field(default=Path("data/kufar_radar.db"))

    # LLM / Gemini
    llm_provider: Literal["gemini"] = Field(default="gemini")
    gemini_api_key: str = Field(..., description="Google Gemini API key")
    llm_primary_model: str = Field(default="gemini-2.5-flash")
    llm_fallback_model: str = Field(default="gemini-2.5-flash-lite")
    llm_min_interval_sec: float = Field(default=8.0, ge=0.0)
    llm_max_daily_calls: int = Field(default=200, ge=1)
    llm_fallback_cooldown_sec: int = Field(default=1800, ge=10)
    llm_request_timeout_sec: float = Field(default=60.0, ge=5.0)
    llm_proxy_url: str | None = Field(default=None)
    llm_max_retries: int = Field(default=2, ge=0)

    # Kufar polling
    kufar_poll_min_sec: int = Field(default=60, ge=15)
    kufar_poll_max_sec: int = Field(default=90, ge=15)
    kufar_jitter_sec: int = Field(default=15, ge=0)
    kufar_request_timeout_sec: float = Field(default=20.0, ge=5.0)
    kufar_max_ads_per_poll: int = Field(default=30, ge=1, le=200)
    kufar_min_description_for_single_photo: int = Field(default=150, ge=0)

    # RAG-lite & alert thresholds
    rag_max_items: int = Field(default=8, ge=0, le=20)
    rag_max_age_days: int = Field(default=14, ge=1, le=90)
    default_min_discount_percent: float = Field(default=10.0, ge=0.0, le=95.0)
    default_min_deal_score: int = Field(default=6, ge=1, le=10)

    # Logging
    log_level: str = Field(default="INFO")

    @field_validator("admin_ids", mode="before")
    @classmethod
    def parse_admin_ids(cls, value: object) -> list[int]:
        if value is None or value == "":
            return []
        if isinstance(value, int):
            return [value]
        if isinstance(value, (list, tuple, set)):
            return [int(v) for v in value]
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned.startswith("["):
                import json

                return [int(v) for v in json.loads(cleaned)]
            return [int(part.strip()) for part in cleaned.split(",") if part.strip()]
        raise ValueError(f"Unsupported ADMIN_IDS format: {type(value)}")

    @field_validator("llm_proxy_url", mode="before")
    @classmethod
    def normalize_proxy(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @property
    def has_admin_restriction(self) -> bool:
        return len(self.admin_ids) > 0


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
