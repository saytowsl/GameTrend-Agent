"""Temporary SQLite and Streamlit AppTest coverage; collectors never use the network."""

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from sqlalchemy import URL, create_engine, delete
from sqlalchemy.exc import OperationalError
from streamlit.testing.v1 import AppTest

import app as ui
from collectors.mock_collector import generate_mock_discussions
import config
from config import Settings
from database import db
from database.models import ContentRecord
from services import dashboard_service as dashboard, ingestion_service as ingestion
from utils.normalizer import ContentItem

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 6, 2, tzinfo=UTC)


def real_item(key="one", **changes):
    return ContentItem(**({
        "source_name": "Steam", "external_id": f"dashboard-test-{key}",
        "source_url": f"https://example.test/unit-test/{key}",
        "title": "CS2 Update [literal]", "content": "Synthetic offline dashboard fixture",
        "game_name": "CS2", "app_id": 730, "published_at": NOW - timedelta(hours=2), "collected_at": NOW,
    } | changes))


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    # New pages call cached service configuration while PROJECT_ROOT is temporarily redirected.
    # Clear the original reader before/after this fixture so later real-database checks stay isolated.
    settings_reader = config.get_settings
    settings_reader.cache_clear()
    path = tmp_path / "dashboard.db"
    engine = create_engine(URL.create("sqlite", database=str(path)))
    rss = tmp_path / "config/rss_sources.yaml"
    rss.parent.mkdir()
    rss.write_text("sources: []\n", encoding="utf-8")
    settings = Settings(database_path=path, rss_sources_path=rss, llm_api_key="unit-test-screen-secret")
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    monkeypatch.setattr(dashboard, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(db, "get_engine", lambda: engine)
    items = [real_item(collected_at=NOW + timedelta(microseconds=123456)),
             real_item("two", game_name="Dota 2", app_id=570, title="Dota fixture"),
             real_item("rss", source_name="RSS fixture", game_name="Stardew Valley", app_id=413150, title="RSS fixture title")]
    assert ingestion.save_content_items(items + generate_mock_discussions(50), engine).inserted_count == 53
    yield engine, settings, tmp_path
    engine.dispose()
    settings_reader.cache_clear()


def open_page(slug="overview"):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=20)
    at.query_params["page"] = slug
    return at.run()


def element(elements, key):
    return next(item for item in elements if item.key == key)


@pytest.mark.parametrize("title,slug", list(ui.PAGES.items()))
def test_all_five_pages_render_from_sqlite(workspace, title, slug):
    at = open_page(slug)
    assert not at.exception
    assert not at.error
    assert title in [header.value for header in at.header]


def test_overview_metrics_and_plotly_charts_are_actual_database_counts(workspace):
    at = open_page()
    assert [metric.value for metric in at.metric[:4]] == ["53", "2", "1", "50"]
    assert len(at.get("plotly_chart")) == 2
    assert at.metric[4].value == "12/06 10:00"


def test_mixed_microsecond_timestamps_load_without_dropping_records(workspace):
    engine, _, _ = workspace
    frame = dashboard.load_dashboard_data(engine)
    assert len(frame) == 53
    assert frame["collected_at"].max().microsecond == 123456
    assert not frame["collected_at"].isna().any()


def test_navigation_and_literal_keyword_game_source_filters(workspace):
    at = open_page()
    at.sidebar.radio[0].set_value("热点资讯列表").run()
    assert not at.exception and len(at.dataframe[0].value) == 3
    element(at.multiselect, "news_games").set_value(["CS2"]).run()
    assert len(at.dataframe[0].value) == 1
    element(at.text_input, "news_keyword").set_value("[literal]").run()
    assert len(at.dataframe[0].value) == 1 and not at.exception
    element(at.text_input, "news_keyword").set_value("no matching fixture [").run()
    assert not at.exception and any("没有匹配" in message.value for message in at.info)
    element(at.button, "reset_news").click().run()
    assert not at.exception and len(at.dataframe[0].value) == 3
    assert element(at.text_input, "news_keyword").value == ""
    element(at.multiselect, "news_sources").set_value(["RSS fixture"]).run()
    assert len(at.dataframe[0].value) == 1 and at.dataframe[0].value.iloc[0]["数据来源"] == "RSS fixture"


def test_news_can_explicitly_filter_mock_data_with_visible_labels(workspace):
    at = open_page("news")
    element(at.selectbox, "news_scope").set_value("仅模拟数据").run()
    assert not at.exception and len(at.dataframe[0].value) == 20
    assert all("模拟数据" in value for value in at.dataframe[0].value["是否模拟"])
    assert at.warning  # Detail view cannot lose the simulation label.


def test_date_filter_and_filtering_empty_results_are_safe(workspace):
    engine, _, _ = workspace
    frame = dashboard.load_dashboard_data(engine)
    filtered = dashboard.filter_records(frame, start=NOW.date(), end=NOW.date(), scope="仅真实数据")
    assert len(filtered) == 3
    empty = dashboard.filter_records(frame, games=["not a game"], keyword="[")
    assert empty.empty
    at = open_page("news")
    element(at.date_input, "news_dates").set_value((datetime(2026, 12, 1).date(),)).run()
    assert not at.exception and any("结束日期" in message.value for message in at.info)


def test_steam_has_five_game_tabs_and_community_has_simulation_banner(workspace):
    steam = open_page("steam")
    assert [tab.label for tab in steam.tabs] == list(ui.STEAM_GAMES.values())
    community = open_page("community")
    assert any("均为合成数据" in warning.value for warning in community.warning)
    element(community.selectbox, "community_game").set_value("CS2").run()
    element(community.selectbox, "community_sentiment").set_value("positive").run()
    assert not community.exception
    assert any("模拟点赞" in node.value for node in community.markdown)


@pytest.mark.parametrize("title,slug", list(ui.PAGES.items()))
def test_every_page_handles_empty_database(workspace, title, slug):
    engine, _, _ = workspace
    with engine.begin() as connection:
        connection.execute(delete(ContentRecord))
    at = open_page(slug)
    assert not at.exception and not at.error
    assert at.info
    if slug == "overview":
        assert [metric.value for metric in at.metric[:4]] == ["0", "0", "0", "0"]
        assert at.metric[4].value == "暂无记录"


def report_for(engine, kind, *, inserted=1, failed=0):
    now = datetime.now(UTC)
    source_kind = "steam" if kind == "all" else kind
    return ingestion.CollectionReport(collector=kind, database_path=str(engine.url.database),
        started_at=now, finished_at=now, sources=[ingestion.SourceCollectionReport(
            collector=source_kind, source_name="UI synthetic task", source_id=f"{source_kind}:unit-test",
            is_mock=source_kind == "mock", started_at=now, finished_at=now,
            received_count=1, collected_count=1, normalized_count=1,
            inserted_count=inserted, write_failed_count=failed,
        )])


@pytest.mark.parametrize("kind,function", [("all", "run_all_collectors"), ("steam", "run_steam_collector"),
                                          ("rss", "run_rss_collector"), ("mock", "run_mock_collector")])
def test_each_collection_button_calls_service_and_refreshes_sqlite(workspace, monkeypatch, kind, function):
    engine, _, _ = workspace
    def worker(*args, **kwargs):
        assert kwargs["engine"] is engine
        added = generate_mock_discussions(50, seed=43)[0] if kind == "mock" else real_item(f"clicked-{kind}")
        assert ingestion.save_content_items([added], engine).inserted_count == 1
        report = report_for(engine, kind)
        ingestion.save_collection_report(report, kwargs["report_path"])
        return report
    run = Mock(side_effect=worker)
    monkeypatch.setattr(ingestion, function, run)
    at = open_page("collect")
    element(at.button, f"collect_{kind}").click().run()
    assert not at.exception and at.success
    run.assert_called_once()
    assert not at.session_state["collection_busy"]
    at.sidebar.radio[0].set_value("首页概览").run()
    assert not at.exception and at.metric[0].value == "54"


def test_collection_failure_is_visible_and_does_not_leak_secret(workspace, monkeypatch):
    engine, settings, _ = workspace
    monkeypatch.setattr(ingestion, "run_steam_collector", Mock(side_effect=RuntimeError(settings.llm_api_key.get_secret_value())))
    at = open_page("collect")
    element(at.button, "collect_steam").click().run()
    assert not at.exception and at.error and not at.session_state["collection_busy"]
    assert settings.llm_api_key.get_secret_value() not in " ".join(message.value for message in at.error)


def test_failed_service_report_is_displayed_without_crashing(workspace, monkeypatch):
    engine, _, _ = workspace
    monkeypatch.setattr(ingestion, "run_steam_collector", Mock(return_value=report_for(engine, "steam", inserted=0, failed=1)))
    at = open_page("collect")
    element(at.button, "collect_steam").click().run()
    assert not at.exception and any("采集失败" in message.value for message in at.error)


def test_database_failure_is_readable_without_traceback_or_secret(workspace, monkeypatch):
    _, settings, _ = workspace
    monkeypatch.setattr(db, "get_engine", Mock(side_effect=OperationalError(
        "synthetic", {}, Exception(settings.llm_api_key.get_secret_value()))))
    at = open_page()
    assert not at.exception and at.error
    assert settings.llm_api_key.get_secret_value() not in at.error[0].value


def test_reports_match_database_and_mock_dates_are_not_collection_times(workspace):
    engine, _, tmp_path = workspace
    good = report_for(engine, "steam")
    good_path = tmp_path / "good.json"
    ingestion.save_collection_report(good, good_path)
    foreign = good.model_copy(update={"task_id": "other-task", "database_path": str(tmp_path / "other.db"),
                                      "finished_at": good.finished_at + timedelta(hours=1)})
    foreign_path = tmp_path / "foreign.json"
    ingestion.save_collection_report(foreign, foreign_path)
    bad = tmp_path / "bad.json"
    bad.write_text("invalid json", encoding="utf-8")
    reports = dashboard.load_collection_reports(str(engine.url.database), [good_path, foreign_path, bad])
    assert len(reports) == 1 and reports[0].task_id == good.task_id
    frame = dashboard.load_dashboard_data(engine)
    assert dashboard.latest_collection_time(frame, reports) == (good.finished_at, True)
    assert dashboard.latest_collection_time(frame.loc[frame["is_mock"]], []) == (None, False)
    session = good.model_copy(update={"task_id": "session-task", "finished_at": good.finished_at + timedelta(hours=2)})
    merged = dashboard.load_collection_reports(str(engine.url.database), [good_path, foreign_path],
                                               session_report=session.model_dump(mode="json"))
    assert merged[0].task_id == "session-task" and len(merged) == 2


def test_credentials_are_redacted_in_text_links_and_downloaded_report(workspace):
    engine, settings, _ = workspace
    secret = settings.llm_api_key.get_secret_value()
    assert secret not in dashboard.safe_text(f"Failure {secret}", settings)
    assert "unknown-secret" not in dashboard.safe_text("https://example.test/?api_key=unknown-secret", settings)
    assert dashboard.safe_url(f"https://example.test/{secret}", settings) is None
    assert dashboard.safe_url("https://example.test/?token=private", settings) is None
    assert dashboard.safe_url("javascript:alert(1)", settings) is None
    assert dashboard.safe_url("https://example.test/news?id=5", settings) is not None
    report = report_for(engine, "steam")
    report.sources[0].errors = [f"API failure {secret}"]
    exported = ui._report_json(report, settings)
    assert secret not in exported
    assert "[已隐藏]" in json.loads(exported)["sources"][0]["errors"][0]
