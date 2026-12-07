"""Validated environment configuration with no credentials in source code."""

from functools import lru_cache
import json
import os
from pathlib import Path
from typing import Annotated, Literal

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, field_validator, model_validator

PROJECT_ROOT = Path(__file__).resolve().parent


class Settings(BaseModel):
    """Configuration shared by the UI and future backend modules."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    app_name: str = Field(default="GameTrend Agent", min_length=1)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    database_path: Path = PROJECT_ROOT / "data" / "gametrend.db"
    http_timeout_seconds: float = Field(default=15, gt=0, allow_inf_nan=False)
    steam_connect_timeout_seconds: float = Field(default=5, gt=0, allow_inf_nan=False)
    steam_max_retries: int = Field(default=2, ge=0, le=5)
    steam_retry_backoff_seconds: float = Field(default=0.5, ge=0, le=10, allow_inf_nan=False)
    rss_sources_path: Path = PROJECT_ROOT / "config" / "rss_sources.yaml"
    rss_connect_timeout_seconds: float = Field(default=5, gt=0, allow_inf_nan=False)
    rss_max_items_per_source: int = Field(default=20, ge=1, le=100)
    steam_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    openai_base_url: HttpUrl = HttpUrl("https://api.openai.com/v1")
    openai_model: str | None = None
    llm_provider: str = Field(default="openai-compatible", min_length=1, max_length=100)
    llm_api_key: SecretStr | None = None
    llm_base_url: HttpUrl = HttpUrl("https://api.openai.com/v1")
    llm_model: str | None = Field(default=None, min_length=1, max_length=200)
    enable_llm: bool = False
    llm_timeout_seconds: float = Field(default=45, gt=0, le=180, allow_inf_nan=False)
    llm_max_retries: int = Field(default=1, ge=0, le=3)
    hotspot_weight_alpha: float = Field(default=0.30, ge=0, le=1, allow_inf_nan=False)
    hotspot_weight_beta: float = Field(default=0.25, ge=0, le=1, allow_inf_nan=False)
    hotspot_weight_gamma: float = Field(default=0.25, ge=0, le=1, allow_inf_nan=False)
    hotspot_weight_delta: float = Field(default=0.20, ge=0, le=1, allow_inf_nan=False)
    hotspot_source_reliability: dict[str, Annotated[int, Field(strict=True, ge=0, le=100)]] = Field(default_factory=dict)

    @field_validator("hotspot_source_reliability", mode="before")
    @classmethod
    def parse_hotspot_reliability(cls, value):
        return json.loads(value) if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_hotspot_weights(self):
        weights = (self.hotspot_weight_alpha, self.hotspot_weight_beta,
                   self.hotspot_weight_gamma, self.hotspot_weight_delta)
        if abs(sum(weights) - 1.0) > 1e-6:
            raise ValueError("热点评分权重 alpha/beta/gamma/delta 之和必须为 1")
        if any(not name.strip() for name in self.hotspot_source_reliability):
            raise ValueError("热点来源可靠性配置的来源名称不能为空")
        if any(type(score) is not int or not 0 <= score <= 100
               for score in self.hotspot_source_reliability.values()):
            raise ValueError("热点来源可靠性评分必须是 0–100 整数")
        return self

    @field_validator("llm_provider", "llm_model", mode="before")
    @classmethod
    def strip_llm_names(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("llm_api_key", mode="before")
    @classmethod
    def normalize_llm_key(cls, value):
        # Normalize configuration input without unwrapping SecretStr or logging it.
        return (value.strip() or None) if isinstance(value, str) else value

    @field_validator("database_path", "rss_sources_path", mode="before")
    @classmethod
    def resolve_database_path(cls, value: str | Path) -> Path:
        path = Path(value).expanduser()
        return (path if path.is_absolute() else PROJECT_ROOT / path).resolve()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Read .env once; existing environment variables take priority."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    return Settings(
        app_name=os.getenv("APP_NAME", "GameTrend Agent"),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        database_path=os.getenv("DATABASE_PATH", "data/gametrend.db"),
        http_timeout_seconds=os.getenv("HTTP_TIMEOUT_SECONDS", "15"),
        steam_connect_timeout_seconds=os.getenv("STEAM_CONNECT_TIMEOUT_SECONDS", "5"),
        steam_max_retries=os.getenv("STEAM_MAX_RETRIES", "2"),
        steam_retry_backoff_seconds=os.getenv("STEAM_RETRY_BACKOFF_SECONDS", "0.5"),
        rss_sources_path=os.getenv("RSS_SOURCES_PATH", "config/rss_sources.yaml"),
        rss_connect_timeout_seconds=os.getenv("RSS_CONNECT_TIMEOUT_SECONDS", "5"),
        rss_max_items_per_source=os.getenv("RSS_MAX_ITEMS_PER_SOURCE", "20"),
        steam_api_key=os.getenv("STEAM_API_KEY") or None,
        openai_api_key=os.getenv("OPENAI_API_KEY") or None,
        openai_base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        openai_model=os.getenv("OPENAI_MODEL") or None,
        llm_provider=os.getenv("LLM_PROVIDER", "openai-compatible"),
        llm_api_key=os.getenv("LLM_API_KEY", "").strip() or None,
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"),
        llm_model=os.getenv("LLM_MODEL", "").strip() or None,
        enable_llm=os.getenv("ENABLE_LLM", "false"),
        llm_timeout_seconds=os.getenv("LLM_TIMEOUT_SECONDS", "45"),
        llm_max_retries=os.getenv("LLM_MAX_RETRIES", "1"),
        hotspot_weight_alpha=os.getenv("HOTSPOT_WEIGHT_ALPHA", "0.30"),
        hotspot_weight_beta=os.getenv("HOTSPOT_WEIGHT_BETA", "0.25"),
        hotspot_weight_gamma=os.getenv("HOTSPOT_WEIGHT_GAMMA", "0.25"),
        hotspot_weight_delta=os.getenv("HOTSPOT_WEIGHT_DELTA", "0.20"),
        hotspot_source_reliability=os.getenv("HOTSPOT_SOURCE_RELIABILITY", "{}"),
    )
