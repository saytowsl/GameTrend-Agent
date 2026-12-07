"""Lazy shared SDK clients; reuse connections across analyzers with identical settings."""

import atexit
from contextvars import ContextVar
import logging
from datetime import UTC, datetime
from threading import Lock
from typing import Literal

from openai import OpenAI
from pydantic import AwareDatetime, BaseModel, Field, HttpUrl

from config import Settings, get_settings

logger = logging.getLogger(__name__)
_lock = Lock()
_clients: dict[tuple, OpenAI] = {}
LLM_EXECUTION_MODE = ContextVar("llm_execution_mode", default="real_llm")


class LLMCallState(BaseModel):
    """Safe audit metadata: never store keys, raw SDK errors, headers or provider bodies."""
    status: Literal["blocked", "failed", "success"]
    execution_mode: Literal["real_llm", "mock"] = Field(default_factory=LLM_EXECUTION_MODE.get)
    attempted: bool
    started_at: AwareDatetime
    finished_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    evidence_urls: list[HttpUrl] = Field(default_factory=list)
    error_code: str | None = None
    response_received: bool = False
    validation_issues: list[str] = Field(default_factory=list)
    task_type: str | None = None
    model: str | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    http_status: int | None = None
    error_category: str | None = None
    retryable: bool = False
    max_attempts: int | None = Field(default=None, ge=1, le=4)


def llm_configuration_check(settings: Settings | None = None) -> dict:
    config = settings or get_settings()
    fields = {"ENABLE_LLM": config.enable_llm,
              "LLM_PROVIDER": bool(config.llm_provider.strip()),
              "LLM_API_KEY": bool(config.llm_api_key and len(config.llm_api_key)),
              "LLM_BASE_URL": bool(config.llm_base_url), "LLM_MODEL": bool(config.llm_model)}
    return {"ready": all(fields.values()), "fields": fields,
            "missing_fields": [name for name, present in fields.items() if not present],
            "notice": "只检查读取与完整性，不代表认证成功；环境变量优先于 .env，LLM_* 为当前配置，OPENAI_* 为历史字段。"}


def get_llm_client(settings: Settings | None = None) -> OpenAI:
    """Do not wrap a shared client in `with`: close only during shutdown or explicit reset.

    The key is retained as SecretStr, never logged. Model/provider names do not change the
    transport; different credentials, endpoints, timeouts or retry settings get separate clients.
    """
    config = settings or get_settings()
    if not config.enable_llm or not config.llm_api_key or not len(config.llm_api_key):
        raise ValueError("LLM must be enabled and configured before obtaining a client")
    key = (config.llm_api_key, str(config.llm_base_url), config.llm_timeout_seconds, config.llm_max_retries)
    with _lock:
        if key not in _clients:
            _clients[key] = OpenAI(api_key=config.llm_api_key.get_secret_value(),
                                  base_url=str(config.llm_base_url), timeout=config.llm_timeout_seconds,
                                  max_retries=config.llm_max_retries)
        return _clients[key]


def close_llm_clients() -> None:
    """Shutdown/reset hook; call only when no requests are in flight."""
    with _lock:
        clients = list(_clients.values())
        _clients.clear()
    for client in clients:
        try:
            client.close()
        except Exception as error:
            logger.warning("LLM client close failed type=%s", type(error).__name__)


atexit.register(close_llm_clients)
