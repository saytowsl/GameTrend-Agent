"""Stored-comment service tests use temporary SQLite and never contact the network."""

from datetime import UTC, datetime
from hashlib import sha256

import pytest
from pydantic import HttpUrl
from sqlalchemy import URL, create_engine, text

from database.db import get_session, init_db
from database.models import ContentRecord
from services.player_insight_service import analyze_stored_player_insights
from tests.test_player_insight_analyzer import comment, inputs, payload
from analyzers.player_insight_analyzer import validate_player_insight_output
from config import PROJECT_ROOT


@pytest.fixture
def engine(tmp_path):
    active = create_engine(URL.create("sqlite", database=str(tmp_path / "player-insights.db")))
    init_db(active)
    yield active
    active.dispose()


def record(item):
    values = item.model_dump(mode="python")
    values["source_url"] = str(item.source_url) if item.source_url else None
    return ContentRecord(**values)


def test_real_empty_game_returns_clear_data_insufficient_and_no_mock_fallback(engine, monkeypatch):
    from services import player_insight_service
    mock = comment("mock", "【模拟】测试评论", is_mock=True)
    with get_session(engine) as session:
        session.add(record(mock))
    called = []
    monkeypatch.setattr(player_insight_service, "analyze_player_comments", lambda *a, **k: called.append(True))

    result = analyze_stored_player_insights({"game_name": "CS2", "data_scope": "real"}, engine=engine)

    assert result.status == "insufficient_data" and result.matched_count == 0
    assert "没有该游戏的真实社区评论" in result.errors[0]
    assert called == []


def test_filters_game_source_type_truth_and_publication_time(engine, monkeypatch):
    from services import player_insight_service
    from analyzers.player_insight_analyzer import PlayerInsightResult
    current = comment("current", "真实 CS2 社区评论。", published=datetime(2026, 12, 3, tzinfo=UTC))
    old = comment("old", "较早评论。", published=datetime(2026, 11, 1, tzinfo=UTC))
    other = comment("other", "Dota 评论。", game="Dota 2", published=datetime(2026, 12, 3, tzinfo=UTC))
    news = current.model_copy(update={"external_id": "news", "source_type": "news",
                                      "source_url": HttpUrl("https://news.example.test/item")})
    mock = comment("mock", "模拟社区评论。", is_mock=True)
    with get_session(engine) as session:
        session.add_all([record(row) for row in (current, old, other, news, mock)])
    captured = {}
    def fake_analyze(rows, **kwargs):
        captured["rows"] = rows
        captured["kwargs"] = kwargs
        return PlayerInsightResult(status="error", error_code="api_error", is_mock=False,
                                   received_count=len(rows), game_name="CS2")
    monkeypatch.setattr(player_insight_service, "analyze_player_comments", fake_analyze)

    result = analyze_stored_player_insights({"game_name": "CS2", "published_from": "2026-12-01T00:00:00Z",
                                             "published_to": "2026-12-04T00:00:00Z", "max_comments": 5},
                                            engine=engine)
    assert result.status == "error" and result.matched_count == 1
    assert len(captured["rows"]) == 1
    assert captured["rows"][0]["external_id"] == "current"
    assert all(row["is_mock"] is False and row["source_type"] == "community" for row in captured["rows"])


def test_mock_scope_requires_explicit_opt_in_and_never_includes_real(engine, monkeypatch):
    from services import player_insight_service
    from analyzers.player_insight_analyzer import PlayerInsightResult
    real = comment("real", "真实社区讨论。")
    mock = comment("mock", "模拟社区讨论。", is_mock=True)
    with get_session(engine) as session:
        session.add_all([record(real), record(mock)])
    seen = []
    def fake(rows, **kwargs):
        seen.extend(rows)
        return PlayerInsightResult(status="mock_analysis", mode="llm", game_name="CS2", is_mock=True,
                                   analysis=validate_player_insight_output(payload([mock]), inputs([mock])),
                                   input_comments=inputs([mock]),
                                   received_count=1)
    # The opt-in gate itself is tested without involving a model.
    skipped = analyze_stored_player_insights({"game_name": "CS2", "data_scope": "mock"}, engine=engine)
    assert skipped.status == "unavailable" and seen == []
    monkeypatch.setattr(player_insight_service, "analyze_player_comments", fake)
    result = analyze_stored_player_insights({"game_name": "CS2", "data_scope": "mock"},
                                            engine=engine, allow_mock=True)
    assert result.status == "mock_analysis" and result.is_mock
    assert len(seen) == 1 and seen[0]["is_mock"] is True


def test_invalid_query_and_database_error_are_readable(engine, monkeypatch):
    invalid = analyze_stored_player_insights({"game_name": "CS2", "published_from": "2026-12-01"}, engine=engine)
    assert invalid.status == "error" and invalid.errors
    from services import player_insight_service
    monkeypatch.setattr(player_insight_service, "get_engine", lambda: (_ for _ in ()).throw(RuntimeError("secret")))
    failed = analyze_stored_player_insights({"game_name": "CS2"})
    assert failed.status == "error" and "secret" not in str(failed.model_dump())


def test_publication_bounds_accept_legacy_no_fractional_seconds(engine, monkeypatch):
    from services import player_insight_service
    from analyzers.player_insight_analyzer import PlayerInsightResult
    instant = datetime(2026, 12, 1, tzinfo=UTC)
    with get_session(engine) as session:
        session.add(record(comment("one", "原始评论。", published=instant)))
    with engine.begin() as connection:
        connection.execute(text("UPDATE content_items SET published_at='2026-12-01 00:00:00'"))
    monkeypatch.setattr(player_insight_service, "analyze_player_comments", lambda *args, **kwargs:
        PlayerInsightResult(status="unavailable", game_name="CS2", is_mock=False))
    result = analyze_stored_player_insights({"game_name": "CS2", "published_from": instant,
                                             "published_to": instant}, engine=engine)
    assert result.matched_count == 1


def test_invalid_range_does_not_call_analyzer(engine, monkeypatch):
    from services import player_insight_service
    called = []
    monkeypatch.setattr(player_insight_service, "analyze_player_comments", lambda *args, **kwargs: called.append(True))
    result = analyze_stored_player_insights({"game_name": "CS2", "published_from": "2026-12-03T00:00:00Z",
                                             "published_to": "2026-12-01T00:00:00Z"}, engine=engine)
    assert result.status == "error" and called == []


def test_unexpected_analyzer_failure_is_logged_without_raw_exception(engine, monkeypatch, caplog):
    from services import player_insight_service
    with get_session(engine) as session:
        session.add(record(comment("one", "原始评论。")))
    def fail(*args, **kwargs):
        raise RuntimeError("secret-fixture")
    monkeypatch.setattr(player_insight_service, "analyze_player_comments", fail)
    result = analyze_stored_player_insights({"game_name": "CS2"}, engine=engine)
    assert result.status == "error" and result.matched_count == 1
    assert "secret-fixture" not in result.model_dump_json() + caplog.text


def test_existing_sqlite_real_comment_queries_never_fall_back_to_mock(monkeypatch):
    from services import player_insight_service
    path = PROJECT_ROOT / "data" / "gametrend.db"
    if not path.exists():
        pytest.skip("Existing local database is not distributed")
    before = sha256(path.read_bytes()).hexdigest()
    called = []
    def no_network(*args, **kwargs):
        called.append(True)
        raise AssertionError("No model call expected for current empty real community dataset")
    monkeypatch.setattr(player_insight_service, "analyze_player_comments", no_network)
    for game in ("CS2", "Dota 2", "PUBG", "Apex Legends", "Stardew Valley"):
        result = analyze_stored_player_insights({"game_name": game})
        assert result.status == "insufficient_data" and result.matched_count == 0
    assert called == []
    assert sha256(path.read_bytes()).hexdigest() == before
