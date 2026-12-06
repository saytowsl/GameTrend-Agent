"""Offline unified-ingestion tests; HTTP fixtures are synthetic, databases temporary."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
import json
import sys
from unittest.mock import Mock

import pytest
import requests
from sqlalchemy import URL, create_engine, select
from sqlalchemy.exc import OperationalError
import yaml

from collectors.rss_collector import RSSFetchResult
from collectors.steam_collector import SteamFetchResult
from database.db import get_session
from database.models import ContentRecord
from services import ingestion_service as service
from utils.normalizer import ContentItem, normalize_content_item


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(requests.Session, "request", Mock(side_effect=AssertionError("Offline test: network forbidden")))


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(URL.create("sqlite", database=str(tmp_path / "unified-test.db")))
    yield engine
    engine.dispose()


def item(key="1", **changes):
    return ContentItem(**({
        "source_name": "Steam", "external_id": f"unit-test-{key}",
        "source_url": f"https://example.test/unit-test/article-{key}",
        "title": "Synthetic news fixture", "content": "Synthetic body, not real Steam news",
        "game_name": "CS2", "app_id": 730,
        "published_at": datetime(2026, 1, 1, tzinfo=UTC),
        "collected_at": datetime(2026, 1, 2, tzinfo=UTC),
    } | changes))


def rss_config(tmp_path, *, enabled=True):
    path = tmp_path / "rss.yaml"
    path.write_text(yaml.safe_dump({"sources": [{
        "name": "Synthetic RSS fixture", "url": "https://example.test/unit-test/feed.xml",
        "enabled": enabled, "category": "gaming",
    }]}), encoding="utf-8")
    return path


def empty_config(tmp_path):
    path = tmp_path / "empty-rss.yaml"
    path.write_text("sources: []\n", encoding="utf-8")
    return path


def test_normalizer_cleans_markup_unicode_whitespace_and_dates():
    local = timezone(timedelta(hours=8))
    raw = item(title="  Cafe\u0301 <b> Update </b> ",
               content='<p>Hello&nbsp; <b>team</b></p><script>do_not_keep()</script>'
                       '[p][b]Patch[/b] [url=https://example.test/]notes[/url][/p]'
                       '[img src="https://example.test/unit-test/image.png"][/img]\x00',
               published_at=datetime(2026, 1, 1, 8, tzinfo=local))
    cleaned = normalize_content_item(raw)
    assert cleaned.title == "Café Update"
    assert cleaned.content == "Hello team\nPatch notes"
    assert cleaned.published_at.isoformat() == "2026-01-01T00:00:00+00:00"
    assert cleaned.source_url == raw.source_url and cleaned.is_mock is False
    assert cleaned.like_count is None and cleaned.comment_count is None
    assert normalize_content_item(cleaned) == cleaned


def test_invalid_records_do_not_prevent_other_inserts(engine):
    empty_title = item().model_copy(update={"title": "<b> </b>"})
    result = service.save_content_items([{"invalid": "synthetic input"}, empty_title, item("valid")], engine)
    assert (result.inserted_count, result.validation_failed_count, result.write_failed_count) == (1, 2, 0)
    assert result.failed_count == 2
    assert len(service.load_analysis_items(engine=engine)) == 1


def test_full_url_normalization_deduplicates_without_losing_article_parameters(engine):
    result = service.save_content_items([
        item("one", source_url="https://EXAMPLE.TEST:443/article?id=1"),
        item("duplicate", source_url="https://example.test/article?id=1"),
        item("two", source_url="https://example.test/article?id=2"),
        item("route", source_url="https://example.test/article?id=1#route"),
    ], engine)
    assert result.normalized_count == 3 and result.inserted_count == 3 and result.duplicate_count == 1


def test_all_collectors_share_one_report_with_real_mock_separation(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "fetch_steam_news", Mock(return_value=SteamFetchResult(
        app_id=730, game_name="CS2", items=[item()], received_count=1,
    )))
    monkeypatch.setattr(service, "fetch_rss_news", lambda source, max_items: RSSFetchResult(
        source=source, items=[item("rss", source_name=source.name, source_url=str(item().source_url))],
        received_count=1, processed_count=1,
    ))
    path = tmp_path / "reports/task.json"
    report = service.run_all_collectors(steam_app_ids=[730], rss_config_path=rss_config(tmp_path),
                                        mock_count=50, engine=engine, report_path=path)
    assert report.status == "success" and report.collector == "all"
    assert report.real_data.collected_count == 2
    assert report.real_data.inserted_count == 1 and report.real_data.duplicate_count == 1
    assert report.mock_data.inserted_count == 50 and report.mock_data.collected_count == 50
    assert report.totals.inserted_count == 51 and report.totals.failed_count == 0
    assert len(service.load_analysis_items(engine=engine)) == 1
    assert report.started_at <= report.finished_at and report.duration_seconds >= 0
    for source in report.sources:
        assert report.started_at <= source.started_at <= source.finished_at <= report.finished_at
    exported = json.loads(path.read_text(encoding="utf-8"))
    assert exported["real_data"]["inserted_count"] == 1
    assert exported["mock_data"]["inserted_count"] == 50
    assert exported["report_path"] == str(path)
    assert exported["task_id"] == report.task_id


def test_repeated_steam_news_is_reported_as_duplicate(engine, monkeypatch):
    monkeypatch.setattr(service, "fetch_steam_news", Mock(return_value=SteamFetchResult(
        app_id=730, items=[item()], received_count=1,
    )))
    first = service.run_steam_collector([730], engine=engine)
    second = service.run_steam_collector([730], engine=engine)
    assert first.real_data.inserted_count == 1
    assert second.real_data.inserted_count == 0 and second.real_data.duplicate_count == 1
    assert first.task_id != second.task_id


def test_repeated_mock_data_is_deduplicated_with_stable_ids(engine):
    first = service.run_mock_collector(50, engine=engine)
    second = service.run_mock_collector(50, engine=engine)
    assert first.mock_data.inserted_count == 50
    assert second.mock_data.inserted_count == 0 and second.mock_data.duplicate_count == 50
    assert second.real_data.collected_count == 0


def test_steam_network_failure_is_separate_from_unknown_news_count(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "fetch_steam_news", Mock(return_value=SteamFetchResult(
        app_id=730, request_failed=True, attempts=3, errors=["Synthetic ReadTimeout after retries"],
    )))
    report = service.run_all_collectors(steam_app_ids=[730], rss_config_path=empty_config(tmp_path),
                                        mock_count=50, engine=engine)
    assert report.status == "partial_failure"
    assert report.real_data.source_failure_count == 1
    assert report.real_data.received_count == report.real_data.failed_count == 0
    assert report.mock_data.inserted_count == 50
    assert "ReadTimeout" in report.sources[0].errors[0]


def test_unexpected_game_failure_does_not_stop_other_games(engine, monkeypatch):
    def fetch(app_id, count):
        if app_id == 730:
            raise RuntimeError("Synthetic collector bug")
        return SteamFetchResult(app_id=570, received_count=1, items=[item(app_id=570, game_name="Dota 2")])
    monkeypatch.setattr(service, "fetch_steam_news", fetch)
    report = service.run_steam_collector([730, 570], engine=engine)
    assert report.status == "partial_failure"
    assert report.real_data.source_failure_count == report.real_data.inserted_count == 1
    assert all(source.finished_at is not None for source in report.sources)


def test_unavailable_rss_does_not_block_other_rss_sources(engine, tmp_path, monkeypatch):
    path = tmp_path / "two-rss.yaml"
    path.write_text(yaml.safe_dump({"sources": [
        {"name": "Unavailable fixture", "url": "https://example.test/unit-test/down.xml", "category": "gaming"},
        {"name": "Working fixture", "url": "https://example.test/unit-test/up.xml", "category": "gaming"},
    ]}), encoding="utf-8")
    def fetch(source, max_items):
        if source.name.startswith("Unavailable"):
            return RSSFetchResult(source=source, source_failed=True, errors=["Synthetic HTTP 503"])
        return RSSFetchResult(source=source, items=[item(source_name=source.name)], received_count=1)
    monkeypatch.setattr(service, "fetch_rss_news", fetch)
    report = service.run_rss_collector(path, engine=engine)
    assert report.status == "partial_failure" and len(report.sources) == 2
    assert report.real_data.inserted_count == report.real_data.source_failure_count == 1


def test_empty_rss_is_skipped_not_falsely_reported_as_collected(engine, tmp_path):
    report = service.run_rss_collector(empty_config(tmp_path), engine=engine)
    assert report.status == "skipped" and report.sources[0].status == "skipped"
    assert report.totals.collected_count == report.totals.source_failure_count == 0
    assert report.sources[0].warnings


def test_disabled_rss_is_skipped_without_network(engine, tmp_path):
    report = service.run_rss_collector(rss_config(tmp_path, enabled=False), engine=engine)
    assert report.status == "skipped" and report.sources[0].skipped


def test_rss_configuration_failure_does_not_block_mock_collection(engine, tmp_path):
    report = service.run_all_collectors(steam_app_ids=[], rss_config_path=tmp_path / "missing.yaml",
                                        mock_count=50, engine=engine)
    assert report.status == "partial_failure" and report.real_data.source_failure_count == 1
    assert report.mock_data.inserted_count == 50


def test_unexpected_rss_loader_exception_is_reported(engine, monkeypatch):
    monkeypatch.setattr(service, "load_rss_sources", Mock(side_effect=RuntimeError("Synthetic loader failure")))
    report = service.run_rss_collector(engine=engine)
    assert report.status == "failed" and report.real_data.source_failure_count == 1
    assert "loader failure" in report.sources[0].errors[0]


def test_unexpected_stage_setup_failure_does_not_block_remaining_stages(engine, tmp_path):
    report = service.run_all_collectors(steam_app_ids=730, rss_config_path=empty_config(tmp_path),
                                        mock_count=50, engine=engine)
    assert report.status == "partial_failure" and report.real_data.source_failure_count == 1
    assert report.mock_data.inserted_count == 50
    assert report.database_path == str(engine.url.database)


def test_cleaning_failures_and_collector_failures_are_both_counted(engine, monkeypatch):
    invalid = item("invalid").model_copy(update={"title": "<b> </b>"})
    monkeypatch.setattr(service, "fetch_steam_news", Mock(return_value=SteamFetchResult(
        app_id=730, items=[item(), invalid], received_count=3, failed_count=1,
    )))
    report = service.run_steam_collector([730], engine=engine)
    assert report.real_data.collected_count == 2 and report.real_data.received_count == 3
    assert report.real_data.validation_failed_count == 2 and report.real_data.inserted_count == 1
    assert report.status == "partial_failure"


def test_provenance_mismatch_is_rejected_not_reclassified(engine, monkeypatch):
    monkeypatch.setattr(service, "generate_mock_discussions", Mock(return_value=[item()]))
    report = service.run_mock_collector(engine=engine)
    assert report.status == "failed" and report.mock_data.validation_failed_count == 1
    assert report.mock_data.inserted_count == report.real_data.inserted_count == 0
    assert "真实性标记" in report.sources[0].errors[0]


def test_database_initialization_failure_is_reported_with_times(engine, monkeypatch):
    monkeypatch.setattr(service, "init_db", Mock(side_effect=OperationalError(
        "synthetic init", {}, Exception("database is read-only"),
    )))
    report = service.run_mock_collector(50, engine=engine)
    assert report.status == "failed" and report.mock_data.write_failed_count == 50
    assert report.mock_data.source_failure_count == 0
    assert report.finished_at is not None and report.sources[0].finished_at is not None
    assert "read-only" in report.sources[0].errors[0]


def test_individual_write_failure_does_not_rollback_other_items(engine, monkeypatch):
    original = service.get_session
    calls = 0
    @contextmanager
    def flaky(active_engine=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OperationalError("synthetic insert", {}, Exception("database is locked"))
        with original(active_engine) as session:
            yield session
    monkeypatch.setattr(service, "get_session", flaky)
    result = service.save_content_items([item("fails"), item("succeeds")], engine)
    assert (result.inserted_count, result.write_failed_count, result.failed_count) == (1, 1, 1)
    with get_session(engine) as session:
        assert session.scalars(select(ContentRecord)).one().external_id == "unit-test-succeeds"


def test_failed_write_does_not_poison_cross_source_deduplication(engine, tmp_path, monkeypatch):
    original = service.get_session
    calls = 0
    @contextmanager
    def flaky(active_engine=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OperationalError("synthetic insert", {}, Exception("temporary lock"))
        with original(active_engine) as session:
            yield session
    monkeypatch.setattr(service, "get_session", flaky)
    monkeypatch.setattr(service, "fetch_steam_news", Mock(return_value=SteamFetchResult(
        app_id=730, items=[item()], received_count=1,
    )))
    monkeypatch.setattr(service, "fetch_rss_news", lambda source, max_items: RSSFetchResult(
        source=source, received_count=1, items=[item("rss", source_name=source.name,
                                                     source_url=str(item().source_url))],
    ))
    report = service.run_all_collectors(steam_app_ids=[730], rss_config_path=rss_config(tmp_path),
                                        mock_count=50, engine=engine)
    assert report.real_data.write_failed_count == 1 and report.real_data.inserted_count == 1
    assert report.sources[1].inserted_count == 1 and report.sources[1].duplicate_count == 0


def test_failed_report_export_does_not_claim_success_or_undo_saved_data(engine, tmp_path):
    report = service.run_mock_collector(50, engine=engine, report_path=tmp_path)
    assert report.mock_data.inserted_count == 50 and report.status == "partial_failure"
    assert report.report_path is None and "报告保存失败" in report.errors[0]
    assert not list(tmp_path.glob(".ingestion-*.tmp"))


def test_cli_runs_selected_source_and_exports_uniform_report(engine, tmp_path, monkeypatch, capsys):
    path = tmp_path / "cli-report.json"
    monkeypatch.setattr(service, "get_engine", lambda: engine)
    monkeypatch.setattr(sys, "argv", ["ingestion_service", "--source", "mock", "--mock-count", "50",
                                     "--report", str(path)])
    assert service.main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["collector"] == "mock" and report["mock_data"]["inserted_count"] == 50
    assert report["real_data"]["collected_count"] == 0 and path.is_file()


def test_cli_defaults_to_all_collectors(tmp_path, monkeypatch, capsys):
    run = Mock(return_value=service.CollectionReport(collector="all", finished_at=datetime.now(UTC)))
    monkeypatch.setattr(service, "run_all_collectors", run)
    monkeypatch.setattr(sys, "argv", ["ingestion_service", "--report", str(tmp_path / "all.json")])
    assert service.main() == 0
    run.assert_called_once()
    assert json.loads(capsys.readouterr().out)["collector"] == "all"
