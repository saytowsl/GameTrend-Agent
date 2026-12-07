"""Growth service integration, including rule generation from the actual local SQLite data."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from unittest.mock import MagicMock

import pytest
from sqlalchemy import URL, create_engine

from config import PROJECT_ROOT
from database.db import get_session, init_db
from database.models import ContentRecord
from services.growth_idea_service import generate_game_growth_ideas
from services.player_insight_service import PlayerInsightReport
from tests.test_growth_idea_agent import NOW, hotspot, insight_result
from tests.test_hotspot_analyzer import item as article
from tests.test_player_insight_analyzer import comment


@pytest.fixture
def engine(tmp_path):
    active = create_engine(URL.create("sqlite", database=str(tmp_path / "growth.db")))
    init_db(active)
    yield active
    active.dispose()


def record(item):
    values = item.model_dump()
    values["source_url"] = str(item.source_url) if item.source_url else None
    return ContentRecord(**values)


def test_real_sqlite_news_produces_actionable_rules_without_api_or_invented_needs(engine, monkeypatch):
    from agents import growth_idea_agent
    forbidden = MagicMock(side_effect=AssertionError("rules must not obtain API clients"))
    monkeypatch.setattr(growth_idea_agent, "get_llm_client", forbidden)
    row = article(title="CS2 patch notes", published=NOW-timedelta(hours=1))
    with get_session(engine) as session:
        session.add(record(row))
    result = generate_game_growth_ideas({"game_name": "CS2", "as_of": NOW}, engine=engine)
    assert result.status == "exploratory" and result.player_insight_status == "insufficient_data"
    assert result.community_comment_count == 0 and len(result.result.ideas) == 6
    assert all(idea.related_hotspots and not idea.related_player_needs for idea in result.result.ideas)
    assert all(idea.evidence_urls[0] == row.source_url for idea in result.result.ideas)
    assert all(idea.confidence <= 0.5 and idea.evidence_level == "exploratory" for idea in result.result.ideas)
    assert any("数据不足" in warning for warning in result.warnings)
    forbidden.assert_not_called()


def test_explicit_validated_insight_is_combined_with_negative_feedback_and_needs(engine):
    row = article(title="CS2 patch notes", published=NOW-timedelta(hours=2))
    with get_session(engine) as session:
        session.add(record(row))
    insight = insight_result()
    result = generate_game_growth_ideas({"game_name": "CS2", "as_of": NOW},
                                        engine=engine, player_insight=insight)
    assert result.status == "exploratory" and result.player_insight_status == "provided"
    assert {row.category for row in result.result.context.selected_needs}.issuperset({"pain_points", "player_needs"})
    assert all(idea.related_hotspots and idea.related_player_needs for idea in result.result.ideas)
    by_id = {row.need_id: row for row in result.result.context.selected_needs}
    assert all(key in by_id for idea in result.result.ideas for key in idea.related_player_needs)
    assert all(by_id[key].comment_ids for idea in result.result.ideas for key in idea.related_player_needs)


def test_mock_data_requires_opt_in_and_is_never_used_for_real_query(engine):
    mock = comment("mock", "【模拟讨论】希望改善游戏体验。", is_mock=True,
                   published=NOW-timedelta(hours=1))
    with get_session(engine) as session:
        session.add(record(mock))
    real = generate_game_growth_ideas({"game_name": "CS2", "as_of": NOW}, engine=engine)
    assert real.status == "insufficient_data" and not real.result.ideas
    skipped = generate_game_growth_ideas({"game_name": "CS2", "as_of": NOW, "data_scope": "mock"}, engine=engine)
    assert skipped.status == "skipped"
    simulated = generate_game_growth_ideas({"game_name": "CS2", "as_of": NOW, "data_scope": "mock"},
                                           engine=engine, allow_mock=True)
    assert simulated.status == "exploratory" and simulated.is_mock is True
    assert simulated.player_insight_status == "not_analyzed"
    assert all(idea.is_mock_source and "模拟" in idea.source_notice for idea in simulated.result.ideas)


def test_llm_insight_failure_does_not_turn_into_fake_player_needs(engine, monkeypatch):
    from services import growth_idea_service
    from agents import growth_idea_agent
    from config import Settings
    row = article(title="CS2 patch notes", published=NOW-timedelta(hours=2))
    player = comment("real", "匹配等待太久，希望增加进度提示。", published=NOW-timedelta(hours=1))
    with get_session(engine) as session:
        session.add_all([record(row), record(player)])
    monkeypatch.setattr(growth_idea_service, "analyze_stored_player_insights", lambda *args, **kwargs:
        PlayerInsightReport(status="error", game_name="CS2", is_mock=False, errors=["API timeout"]))
    monkeypatch.setattr(growth_idea_agent, "get_settings", lambda: Settings())
    result = generate_game_growth_ideas({"game_name": "CS2", "as_of": NOW}, engine=engine, use_llm=True)
    assert result.status == "exploratory" and result.player_insight_status == "error"
    assert result.result.context.insight is None
    assert all(not idea.related_player_needs for idea in result.result.ideas)
    assert result.result.llm_error_code == "llm_unavailable"


def test_wrong_scope_game_and_future_comment_are_rejected(engine):
    future = insight_result()
    too_early = NOW-timedelta(days=1)
    report = generate_game_growth_ideas({"game_name": "CS2", "as_of": too_early}, engine=engine,
                                        player_insight=future)
    assert report.status == "error" and any("之后" in value for value in report.errors)
    wrong_game = generate_game_growth_ideas({"game_name": "Dota 2", "as_of": NOW}, engine=engine,
                                            player_insight=insight_result())
    assert wrong_game.status == "error"
    wrong_scope = generate_game_growth_ideas({"game_name": "CS2", "as_of": NOW}, engine=engine,
                                             player_insight=insight_result(mock=True))
    assert wrong_scope.status == "error"


@pytest.mark.parametrize("query", [
    {"game_name": ""}, {"game_name": "CS2", "window": "48h"},
    {"game_name": "CS2", "data_scope": "all"}, {"game_name": "CS2", "idea_count": 4},
    {"game_name": "CS2", "as_of": "2026-12-06"}, {"game_name": "CS2", "min_score": True},
])
def test_invalid_parameters_return_readable_errors(engine, query):
    assert generate_game_growth_ideas(query, engine=engine).status == "error"


def test_database_and_pipeline_exceptions_are_logged_without_secret(engine, monkeypatch, caplog):
    from services import growth_idea_service
    def fail(*args, **kwargs):
        raise RuntimeError("secret-fixture-do-not-echo")
    monkeypatch.setattr(growth_idea_service, "analyze_hotspots", fail)
    result = generate_game_growth_ideas({"game_name": "CS2"}, engine=engine)
    assert result.status == "error"
    assert "secret-fixture-do-not-echo" not in result.model_dump_json() + caplog.text


def test_existing_local_database_generates_at_least_five_different_types_without_mutation():
    path = PROJECT_ROOT / "data" / "gametrend.db"
    if not path.exists():
        pytest.skip("Existing local business DB is not distributed")
    before = sha256(path.read_bytes()).hexdigest()
    report = generate_game_growth_ideas({"game_name": "CS2", "window": "30d",
                                        "as_of": "2026-12-07T04:00:00Z"})
    assert report.status == "exploratory" and len(report.result.ideas) >= 5
    assert len({idea.idea_subtype for idea in report.result.ideas}) >= 5
    assert {idea.idea_type for idea in report.result.ideas} == {"内容运营", "活动运营", "用户增长"}
    actual_urls = {str(url) for row in report.result.context.selected_hotspots for url in row.evidence_urls}
    assert all(set(str(url) for url in idea.evidence_urls).issubset(actual_urls) for idea in report.result.ideas)
    assert all(row.is_mock_source is False for row in report.result.ideas)
    assert report.player_insight_status == "insufficient_data"
    assert sha256(path.read_bytes()).hexdigest() == before
