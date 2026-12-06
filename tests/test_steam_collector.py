"""Synthetic offline HTTP fixtures only; these are never live Steam evidence."""

import json
from unittest.mock import Mock

import pytest
import requests

from collectors import steam_collector as steam
from config import Settings


@pytest.fixture(autouse=True)
def http_get(monkeypatch):
    """Block real network access for every unit test in this module."""
    get = Mock(side_effect=AssertionError("Offline unit test attempted a network request"))
    monkeypatch.setattr(requests.Session, "get", get)
    monkeypatch.setattr(steam, "get_settings", lambda: Settings())
    monkeypatch.setattr(steam.time, "sleep", Mock())
    return get


def news(**changes):
    return {
        "gid": "unit-test-news-1", "title": "Synthetic unit-test title",
        "contents": "Synthetic fixture, not an actual Steam API response.",
        "url": "https://example.com/unit-test/news-1", "date": 1767225600, "appid": 730,
    } | changes


def response(items=None, *, status=200, payload=None):
    result = requests.Response()
    result.status_code = status
    result.url = steam.STEAM_NEWS_URL
    result.encoding = "utf-8"
    result._content = json.dumps(
        payload if payload is not None else {"appnews": {"appid": 730, "newsitems": items or []}}
    ).encode()
    result._content_consumed = True
    return result


def test_fetch_normalizes_real_news_and_sets_request_parameters(http_get):
    http_get.side_effect = None
    http_get.return_value = response([news()])
    result = steam.fetch_steam_news(730)
    assert result.success_count == 1
    assert result.received_count == 1
    assert result.failed_count == 0
    assert not result.request_failed
    item = result.items[0]
    assert item.app_id == 730 and item.game_name == "CS2"
    assert item.source_name == "Steam" and item.is_mock is False
    assert item.external_id == "730:unit-test-news-1"
    assert item.title == "Synthetic unit-test title"
    assert item.content == news()["contents"]
    assert str(item.source_url) == news()["url"]
    assert item.published_at.isoformat() == "2026-01-01T00:00:00+00:00"
    http_get.assert_called_once_with(
        steam.STEAM_NEWS_URL, params={"appid": 730, "count": 10, "maxlength": 0},
        timeout=(5, 15), headers={"User-Agent": "GameTrendAgent/0.1"},
    )


@pytest.mark.parametrize("app_id,name", list(steam.STEAM_GAMES.items()))
def test_all_five_games_have_names(http_get, app_id, name):
    http_get.side_effect = None
    http_get.return_value = response(payload={"appnews": {
        "appid": app_id, "newsitems": [news(appid=app_id)],
    }})
    result = steam.fetch_steam_news(app_id, count=3, maxlength=200)
    assert result.items[0].game_name == name
    assert result.items[0].app_id == app_id
    assert http_get.call_args.kwargs["params"] == {"appid": app_id, "count": 3, "maxlength": 200}


def test_custom_timeouts_are_used(http_get, monkeypatch):
    monkeypatch.setattr(steam, "get_settings", lambda: Settings(
        steam_connect_timeout_seconds=2, http_timeout_seconds=7,
    ))
    http_get.side_effect = None
    http_get.return_value = response()
    steam.fetch_steam_news(730)
    assert http_get.call_args.kwargs["timeout"] == (2, 7)


def test_duplicate_urls_and_invalid_items_are_counted_separately(http_get):
    http_get.side_effect = None
    http_get.return_value = response([
        news(), news(gid="different-id-same-url"), news(url="invalid-url"),
        news(title="  "), news(date=10**25), news(appid=570), None,
    ])
    result = steam.fetch_steam_news(730)
    assert (result.received_count, result.success_count, result.duplicate_count, result.failed_count) == (7, 1, 1, 5)
    assert len(result.errors) == 5
    assert not result.request_failed


def test_empty_news_is_success_not_network_failure(http_get):
    http_get.side_effect = None
    http_get.return_value = response()
    result = steam.fetch_steam_news(730)
    assert not result.request_failed and result.success_count == result.failed_count == 0


@pytest.mark.parametrize("first_failure", [
    requests.ConnectTimeout("synthetic connect timeout"),
    requests.ReadTimeout("synthetic read timeout"),
    requests.ConnectionError("synthetic connection failure"),
    response(status=429), response(status=500), response(status=502),
    response(status=503), response(status=504),
])
def test_transient_failures_retry_then_succeed(http_get, first_failure):
    http_get.side_effect = [first_failure, response([news()])]
    result = steam.fetch_steam_news(730)
    assert result.success_count == 1 and result.attempts == 2
    steam.time.sleep.assert_called_once_with(0.5)


def test_exhausted_retries_return_readable_error(http_get):
    http_get.side_effect = requests.ReadTimeout("synthetic read timeout")
    result = steam.fetch_steam_news(730)
    assert result.request_failed and result.attempts == 3
    assert result.items == [] and result.failed_count == 0
    assert "ReadTimeout" in result.errors[0] and "730" in result.errors[0]
    assert [call.args[0] for call in steam.time.sleep.call_args_list] == [0.5, 1.0]


def test_permanent_http_error_is_not_retried(http_get):
    http_get.side_effect = None
    http_get.return_value = response(status=404)
    result = steam.fetch_steam_news(730)
    assert result.request_failed and result.attempts == 1
    assert "HTTP 404" in result.errors[0]
    steam.time.sleep.assert_not_called()


def test_invalid_json_is_reported(http_get):
    malformed = response()
    malformed._content = b"not json"
    http_get.side_effect = None
    http_get.return_value = malformed
    result = steam.fetch_steam_news(730)
    assert result.request_failed and "JSON" in result.errors[0]
    assert result.attempts == 1


@pytest.mark.parametrize("payload", [
    [], {"error": "synthetic API error"}, {"appnews": {}},
    {"appnews": {"appid": 570, "newsitems": []}},
    {"appnews": {"appid": 730, "newsitems": {}}},
])
def test_invalid_envelope_is_reported(http_get, payload):
    http_get.side_effect = None
    http_get.return_value = response(payload=payload)
    result = steam.fetch_steam_news(730)
    assert result.request_failed and "响应结构" in result.errors[0]


@pytest.mark.parametrize("app_id,count,maxlength", [
    (0, 10, 0), (-1, 10, 0), (True, 10, 0), (730, 0, 0),
    (730, -1, 0), (730, 10, -1), (730, "10", 0),
])
def test_invalid_parameters_do_not_make_requests(http_get, app_id, count, maxlength):
    result = steam.fetch_steam_news(app_id, count=count, maxlength=maxlength)
    assert result.request_failed and result.attempts == 0
    assert "参数或配置无效" in result.errors[0]
    http_get.assert_not_called()
