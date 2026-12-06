"""Synthetic RSS/Atom fixtures for offline tests, never real-source evidence."""

from datetime import UTC, datetime
from unittest.mock import Mock
from xml.sax.saxutils import escape

import pytest
import requests
from sqlalchemy import URL, create_engine, select
import yaml

from collectors import rss_collector as rss
from config import PROJECT_ROOT, Settings, get_settings
from database.db import get_session
from database.models import ContentRecord
from services.ingestion_service import save_news_items
from utils.normalizer import ContentItem


@pytest.fixture(autouse=True)
def http_get(monkeypatch):
    get = Mock(side_effect=AssertionError("Offline RSS test attempted a network request"))
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(rss, "get_settings", lambda: Settings())
    return get


@pytest.fixture
def source():
    return rss.RSSSource(name="Synthetic test source", url="https://example.test/unit-test/feed.xml",
                         enabled=True, category="gaming")


def entry(*, title="Synthetic RSS title", summary="Synthetic summary", link="https://example.test/unit-test/article",
          published="Thu, 01 Jan 2026 08:00:00 +0800"):
    fields = {"title": title, "description": summary, "link": link, "pubDate": published}
    return "<item>" + "".join(f"<{key}>{escape(value)}</{key}>"
                              for key, value in fields.items() if value is not None) + "</item>"


def feed(*entries):
    return ('<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel>'
            '<title>Synthetic fixture feed</title><link>https://example.test/</link>'
            '<description>Offline test data only</description>' + "".join(entries) + '</channel></rss>').encode()


def response(content, *, status=200, url="https://example.test/unit-test/feed.xml"):
    result = requests.Response()
    result.status_code = status
    result.url = url
    result._content = content
    result._content_consumed = True
    return result


def write_config(tmp_path, sources):
    path = tmp_path / "rss_sources.yaml"
    path.write_text(yaml.safe_dump({"sources": sources}), encoding="utf-8")
    return path


def source_dict(name="Synthetic source", url="https://example.test/unit-test/feed.xml", **changes):
    return {"name": name, "url": url, "enabled": True, "category": "gaming"} | changes


def test_parse_rss_preserves_attribution_summary_and_utc_time(source):
    result = rss.parse_rss_feed(feed(entry()), source)
    assert not result.source_failed
    assert (result.received_count, result.processed_count, result.success_count) == (1, 1, 1)
    item = result.items[0]
    assert isinstance(item, ContentItem)
    assert item.title == "Synthetic RSS title" and item.content == "Synthetic summary"
    assert item.source_name == source.name
    assert str(item.source_url) == "https://example.test/unit-test/article"
    assert item.published_at == datetime(2026, 1, 1, tzinfo=UTC)
    assert item.is_mock is False
    assert result.source.category == "gaming"
    assert item.external_id.startswith("rss:")


def test_atom_is_supported(source):
    xml = b'''<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
      <title>Synthetic Atom fixture</title><id>urn:unit-test:feed</id>
      <updated>2026-01-01T00:00:00Z</updated><entry>
      <title>Synthetic Atom title</title><id>urn:unit-test:entry</id>
      <link rel="alternate" href="https://example.test/unit-test/atom-article"/>
      <published>2026-01-01T08:00:00+08:00</published>
      <summary>Synthetic Atom summary</summary></entry></feed>'''
    result = rss.parse_rss_feed(xml, source)
    assert result.success_count == 1
    assert result.items[0].content == "Synthetic Atom summary"
    assert result.items[0].published_at == datetime(2026, 1, 1, tzinfo=UTC)


def test_missing_summary_is_empty_not_invented(source):
    result = rss.parse_rss_feed(feed(entry(summary=None)), source)
    assert result.success_count == 1 and result.items[0].content == ""


@pytest.mark.parametrize("changes", [
    {"published": None}, {"published": "not a real date"}, {"link": None},
    {"link": ""}, {"link": "javascript:alert(1)"}, {"link": "ftp://example.test/file"},
])
def test_missing_or_invalid_date_and_link_are_skipped(source, changes):
    result = rss.parse_rss_feed(feed(entry(**changes), entry(link="https://example.test/unit-test/valid")), source)
    assert result.success_count == 1 and result.skipped_count == 1
    assert result.warnings and not result.source_failed


def test_updated_timestamp_does_not_masquerade_as_publication(source):
    xml = b'''<feed xmlns="http://www.w3.org/2005/Atom"><title>Fixture</title>
      <entry><title>Updated-only fixture</title><id>urn:unit-test:updated-only</id>
      <link href="https://example.test/unit-test/updated-only"/>
      <updated>2026-01-01T00:00:00Z</updated></entry></feed>'''
    result = rss.parse_rss_feed(xml, source)
    assert result.skipped_count == 1 and result.success_count == 0
    assert any("发布时间" in warning for warning in result.warnings)


def test_missing_title_is_invalid_without_losing_other_items(source):
    result = rss.parse_rss_feed(feed(entry(title=None), entry()), source)
    assert result.success_count == result.failed_count == 1
    assert result.errors and not result.source_failed


@pytest.mark.parametrize("guid", [
    "<guid>opaque-news-id</guid>",
    '<guid isPermaLink="false">opaque-news-id</guid>',
    "<guid>https://example.test/unit-test/guid-only</guid>",
])
def test_guid_without_an_explicit_article_link_is_not_used_as_a_url(source, guid):
    xml_entry = entry(link=None).replace("</item>", guid + "</item>")
    result = rss.parse_rss_feed(feed(xml_entry), source)
    assert result.skipped_count == 1 and result.success_count == 0
    assert any("原始链接" in warning for warning in result.warnings)


def test_relative_article_link_uses_final_download_url(source):
    result = rss.parse_rss_feed(feed(entry(link="../article")), source,
                                document_url="https://example.test/redirected/feeds/rss.xml")
    assert str(result.items[0].source_url) == "https://example.test/redirected/article"


def test_deduplication_uses_source_url_and_stable_ids(source):
    result = rss.parse_rss_feed(feed(entry(), entry(title="Same URL different title")), source)
    assert result.success_count == result.duplicate_count == 1
    again = rss.parse_rss_feed(feed(entry(title="Edited title")), source)
    assert result.items[0].external_id == again.items[0].external_id


def test_feed_is_limited_in_original_order(source):
    xml = feed(*(entry(link=f"https://example.test/unit-test/{position}") for position in range(5)))
    result = rss.parse_rss_feed(xml, source, max_items=2)
    assert (result.received_count, result.processed_count, result.success_count, result.limited_count) == (5, 2, 2, 3)
    assert str(result.items[0].source_url).endswith("/0")


@pytest.mark.parametrize("limit", [0, -1, 101, True, "10"])
def test_invalid_limits_are_reported_without_network(source, http_get, limit):
    result = rss.fetch_rss_news(source, max_items=limit)
    assert result.source_failed and result.errors
    http_get.assert_not_called()


@pytest.mark.parametrize("raw", [
    b"", b"not RSS", b"<html><body>Ordinary web page</body></html>",
    b"<rss version='2.0'><channel><item><title>Truncated XML", b"https://example.test/not-to-fetch",
])
def test_invalid_xml_and_ordinary_web_pages_are_rejected(source, raw):
    result = rss.parse_rss_feed(raw, source)
    assert result.source_failed and result.errors and not result.items


def test_valid_empty_feed_is_not_an_error(source):
    result = rss.parse_rss_feed(feed(), source)
    assert not result.source_failed and result.success_count == 0


def test_downloader_passes_only_bytes_to_feedparser_with_timeouts(source, http_get, monkeypatch):
    parse = Mock(wraps=rss.feedparser.parse)
    monkeypatch.setattr(rss.feedparser, "parse", parse)
    monkeypatch.setattr(rss, "get_settings", lambda: Settings(
        rss_connect_timeout_seconds=2, http_timeout_seconds=7, rss_max_items_per_source=1,
    ))
    http_get.side_effect = None
    http_get.return_value = response(feed(entry(), entry(link="https://example.test/unit-test/2")))
    result = rss.fetch_rss_news(source)
    assert result.success_count == 1 and result.limited_count == 1
    assert http_get.call_args.kwargs["timeout"] == (2, 7)
    assert http_get.call_args.kwargs["stream"] is True
    assert isinstance(parse.call_args.args[0], bytes)


@pytest.mark.parametrize("error", [requests.ConnectTimeout("fixture timeout"),
                                     requests.ReadTimeout("fixture timeout"),
                                     requests.ConnectionError("fixture failure")])
def test_network_errors_return_diagnostics(source, http_get, error):
    http_get.side_effect = error
    result = rss.fetch_rss_news(source)
    assert result.source_failed and type(error).__name__ in result.errors[0]
    assert result.items == []


def test_http_error_is_reported(source, http_get):
    http_get.side_effect = None
    http_get.return_value = response(b"Not found", status=404)
    result = rss.fetch_rss_news(source)
    assert result.source_failed and "404" in result.errors[0]


def test_feed_download_size_is_bounded(source, http_get, monkeypatch):
    monkeypatch.setattr(rss, "MAX_FEED_BYTES", 32)
    http_get.side_effect = None
    http_get.return_value = response(feed(entry()))
    result = rss.fetch_rss_news(source)
    assert result.source_failed and "下载超过" in result.errors[0]


def test_disabled_source_is_never_downloaded(source, http_get):
    result = rss.fetch_rss_news(source.model_copy(update={"enabled": False}))
    assert result.disabled and not result.source_failed
    http_get.assert_not_called()


def test_load_config_preserves_all_four_fields(tmp_path):
    path = write_config(tmp_path, [source_dict(), source_dict(
        name="Disabled fixture", url="https://example.test/unit-test/disabled", enabled=False,
    )])
    loaded = rss.load_rss_sources(path)
    assert not loaded.errors and len(loaded.sources) == 2
    assert loaded.sources[0].name == "Synthetic source"
    assert loaded.sources[0].category == "gaming"
    assert loaded.sources[1].enabled is False


def test_bad_source_config_does_not_hide_valid_sources(tmp_path):
    path = write_config(tmp_path, [source_dict(url="not a URL"), source_dict(),
                                  source_dict(enabled="false"), {"name": "Missing fields"}])
    loaded = rss.load_rss_sources(path)
    assert len(loaded.sources) == 1 and len(loaded.errors) == 3


def test_duplicate_source_names_and_urls_are_reported(tmp_path):
    path = write_config(tmp_path, [source_dict(), source_dict(name="Other name"),
                                  source_dict(url="https://example.test/unit-test/other")])
    loaded = rss.load_rss_sources(path)
    assert len(loaded.sources) == 1 and len(loaded.errors) == 2


@pytest.mark.parametrize("document", ["sources: [", "sources: nope", "[]", "other: []",
                                      "!!python/object/apply:os.getcwd []"])
def test_invalid_and_unsafe_yaml_returns_readable_error(tmp_path, document):
    path = tmp_path / "bad.yaml"
    path.write_text(document, encoding="utf-8")
    result = rss.load_rss_sources(path)
    assert not result.sources and result.errors


def test_missing_config_is_reported(tmp_path):
    result = rss.load_rss_sources(tmp_path / "missing.yaml")
    assert result.errors and "配置加载失败" in result.errors[0]


def test_empty_configuration_does_not_make_network_requests(tmp_path, http_get):
    result = rss.collect_rss_sources(write_config(tmp_path, []))
    assert not result.errors and not result.results and result.warnings
    http_get.assert_not_called()


def test_shipped_configuration_stays_empty_and_does_not_shadow_config_module():
    path = PROJECT_ROOT / "config/rss_sources.yaml"
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == {"sources": []}
    assert not (path.parent / "__init__.py").exists()
    assert Settings(rss_sources_path="config/rss_sources.yaml").rss_sources_path == path


def test_sources_are_independent_and_deduplicate_across_feeds(tmp_path, http_get):
    path = write_config(tmp_path, [source_dict(name=f"Fixture {number}",
        url=f"https://example.test/unit-test/feed-{number}.xml") for number in range(3)])
    http_get.side_effect = [requests.ConnectionError("Synthetic first source failure"),
                           response(feed(entry())), response(feed(entry()))]
    result = rss.collect_rss_sources(path)
    assert result.failed_source_count == 1 and result.success_count == 1
    assert result.results[1].success_count == 1 and result.results[2].duplicate_count == 1
    assert http_get.call_count == 3


def test_rss_environment_configuration(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("RSS_SOURCES_PATH", "config/another.yaml")
    monkeypatch.setenv("RSS_CONNECT_TIMEOUT_SECONDS", "3")
    monkeypatch.setenv("RSS_MAX_ITEMS_PER_SOURCE", "8")
    try:
        settings = get_settings()
        assert settings.rss_sources_path == PROJECT_ROOT / "config/another.yaml"
        assert settings.rss_connect_timeout_seconds == 3
        assert settings.rss_max_items_per_source == 8
    finally:
        get_settings.cache_clear()


def test_rss_items_reuse_sqlite_ingestion_and_cross_run_deduplication(source, tmp_path):
    engine = create_engine(URL.create("sqlite", database=str(tmp_path / "rss-test.db")))
    try:
        parsed = rss.parse_rss_feed(feed(entry()), source)
        first = save_news_items(parsed.items, engine)
        second = save_news_items(parsed.items, engine)
        assert first.inserted_count == 1 and second.duplicate_count == 1
        with get_session(engine) as session:
            saved = ContentItem.model_validate(session.scalars(select(ContentRecord)).one())
            assert saved.source_name == source.name and saved.source_url == parsed.items[0].source_url
            assert saved.is_mock is False
    finally:
        engine.dispose()
