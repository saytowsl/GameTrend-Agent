"""Verify module availability and the contract future collectors must follow."""

from datetime import UTC, datetime
from importlib import import_module

from pydantic import ValidationError
import pytest

from config import PROJECT_ROOT, Settings, get_settings
from utils.normalizer import ContentItem


@pytest.mark.parametrize("module", [
    "app", "config", "collectors.steam_collector", "collectors.rss_collector",
    "collectors.mock_collector", "database.models", "database.db",
    "services.ingestion_service", "analyzers.llm_analyzer", "utils.normalizer",
])
def test_modules_import(module):
    assert import_module(module) is not None


def test_real_content_requires_attribution():
    data = dict(source_name="Steam", external_id="news-1", title="Update",
                published_at=datetime.now(UTC))
    with pytest.raises(ValidationError):
        ContentItem(**data)
    item = ContentItem(**data, source_url="https://store.steampowered.com/news/")
    assert item.is_mock is False
    with pytest.raises(ValidationError):
        ContentItem(**{**data, "source_name": "  "}, source_url=str(item.source_url))


def test_mock_content_requires_explicit_flag():
    data = dict(source_name="mock", external_id="mock-1", title="Mock update",
                published_at=datetime.now(UTC))
    with pytest.raises(ValidationError):
        ContentItem(**data)
    assert ContentItem(**data, is_mock=True).is_mock is True


def test_invalid_url_and_naive_timestamp_are_rejected():
    data = dict(source_name="Steam", external_id="news-1", title="Update",
                published_at=datetime.now(UTC))
    with pytest.raises(ValidationError):
        ContentItem(**data, source_url="not-a-url")
    with pytest.raises(ValidationError):
        ContentItem(**{**data, "published_at": datetime(2026, 1, 1)}, is_mock=True)


def test_configuration_validation():
    assert Settings(database_path="data/test.db").database_path == PROJECT_ROOT / "data/test.db"
    with pytest.raises(ValidationError):
        Settings(http_timeout_seconds=0)
    with pytest.raises(ValidationError):
        Settings(log_level="INVALID")
    assert "unit-test-secret" not in repr(Settings(openai_api_key="unit-test-secret"))


def test_environment_variables_override_defaults(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("APP_NAME", "Environment test")
    monkeypatch.setenv("HTTP_TIMEOUT_SECONDS", "8")
    try:
        assert get_settings().app_name == "Environment test"
        assert get_settings().http_timeout_seconds == 8
    finally:
        get_settings.cache_clear()


def test_example_configuration_does_not_contain_api_keys():
    """Report field names only, never echo a mistakenly configured credential."""
    from dotenv import dotenv_values

    nonempty_fields = [name for name, value in dotenv_values(PROJECT_ROOT / ".env.example").items()
                       if name in {"STEAM_API_KEY", "OPENAI_API_KEY", "LLM_API_KEY"} and value]
    assert not nonempty_fields, "模板中的密钥字段必须留空：" + ", ".join(nonempty_fields)
