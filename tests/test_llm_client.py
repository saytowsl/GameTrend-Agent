"""Connection reuse across analyzers; all SDK calls are offline mocks."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest

from analyzers import llm_analyzer, player_insight_analyzer
from config import Settings
from tests.test_llm_analyzer import reply as news_reply, news
from tests.test_player_insight_analyzer import api_reply, comment, payload
from utils import llm_client


@pytest.fixture
def factory(monkeypatch):
    llm_client.close_llm_clients()
    sdk = MagicMock()
    monkeypatch.setattr(llm_client, "OpenAI", sdk)
    yield sdk
    llm_client.close_llm_clients()


def settings(**changes):
    return Settings(**({"enable_llm": True, "llm_api_key": "test-key-not-real",
                       "llm_model": "test-model", "llm_base_url": "https://example.test/v1"} | changes))


def test_same_transport_configuration_reuses_one_client_and_closes_once(factory):
    first = llm_client.get_llm_client(settings())
    second = llm_client.get_llm_client(settings(llm_model="different-model"))
    assert first is second
    factory.assert_called_once()
    factory.return_value.close.assert_not_called()
    llm_client.close_llm_clients()
    factory.return_value.close.assert_called_once()


def test_parallel_acquisition_constructs_one_client(factory):
    with ThreadPoolExecutor(max_workers=4) as workers:
        clients = list(workers.map(lambda _: llm_client.get_llm_client(settings()), range(8)))
    assert all(client is clients[0] for client in clients)
    factory.assert_called_once()


def test_both_analyzers_share_client_and_preserve_their_output_contracts(factory, monkeypatch):
    config = settings()
    monkeypatch.setattr(llm_analyzer, "get_settings", lambda: config)
    monkeypatch.setattr(player_insight_analyzer, "get_settings", lambda: config)
    rows = [comment("one", "匹配等待时间长，希望增加状态说明。")]
    factory.return_value.chat.completions.create.side_effect = [news_reply(), api_reply(payload(rows))]

    news_result = llm_analyzer.analyze_game_news(news())
    insight_result = player_insight_analyzer.analyze_player_comments(rows)

    assert news_result.status == insight_result.status == "success"
    assert news_result.analysis.evidence_urls and insight_result.analysis.evidence
    assert factory.call_count == 1
    assert factory.return_value.chat.completions.create.call_count == 2
    factory.return_value.close.assert_not_called()


def test_configuration_changes_rebuild_client_and_disabled_mode_never_builds(factory):
    llm_client.get_llm_client(settings())
    llm_client.get_llm_client(settings(llm_timeout_seconds=5))
    assert factory.call_count == 2
    with pytest.raises(ValueError):
        llm_client.get_llm_client(Settings())
    assert factory.call_count == 2
