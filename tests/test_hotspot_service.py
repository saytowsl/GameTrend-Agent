"""Hotspot report integration against temporary and existing SQLite datasets."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest
from pydantic import HttpUrl, ValidationError
from sqlalchemy import URL, create_engine

from config import PROJECT_ROOT
from database.db import get_session, init_db
from database.models import ContentRecord
from services.data_fusion_service import FusionIssue, FusionResult
from services.hotspot_service import (
    Hotspot,
    HotspotQuery,
    analyze_24h,
    analyze_30d,
    analyze_7d,
    analyze_hotspots,
    _record_groups,
)
from services.data_fusion_service import EventLink
from tests.test_hotspot_analyzer import NOW, item


@pytest.fixture
def engine(tmp_path):
    active = create_engine(URL.create("sqlite", database=str(tmp_path / "hotspot.db")))
    init_db(active)
    yield active
    active.dispose()


def record(row):
    values = row.model_dump(mode="python")
    values["source_url"] = str(row.source_url) if row.source_url else None
    return ContentRecord(**values)


def test_service_supports_all_requested_time_windows_and_no_fake_trend(engine):
    rows = [
        item(title="CS2 patch notes version update", published=NOW - timedelta(hours=12)),
        item(title="Dota guide walkthrough", source="Steam", external_id="dota",
             game="Dota 2", published=NOW - timedelta(days=3)),
        item(title="Tournament esports championship", source="Steam", external_id="old",
             published=NOW - timedelta(days=20)),
    ]
    with get_session(engine) as session:
        session.add_all([record(row) for row in rows])

    daily = analyze_24h(as_of=NOW, engine=engine)
    weekly = analyze_7d(as_of=NOW, engine=engine)
    monthly = analyze_30d(as_of=NOW, engine=engine)

    assert [row.input_count for row in (daily, weekly, monthly)] == [1, 2, 3]
    assert daily.hotspots[0].topic_category == "版本更新"
    assert weekly.hotspots[1].game_name == "Dota 2"
    for report in (daily, weekly, monthly):
        assert all(row.trend_score is None for row in report.hotspots)
        assert not report.heat_evidence_sufficient
        assert all(row.confidence == "low" for row in report.hotspots)
        assert all(row.score_evidence.trend.startswith("热度证据不足")
                   for row in report.hotspots)
        assert "不构成玩家热度排名" in report.notices[1]


def test_event_candidates_build_one_hotspot_but_keep_both_source_records(engine):
    body = ("Developers shared a detailed update covering matchmaking, map changes, and "
            "several balance adjustments for this release. The full notes explain the affected "
            "systems and planned rollout schedule for players across all regions.")
    steam = item(source="Steam", external_id="steam", title="CS2 version 2.0 patch notes",
                 content=body, published=NOW - timedelta(hours=6))
    rss = item(source="Verified gaming RSS", external_id="rss", title="CS2 version 2.0 patch notes update",
               content=body, published=NOW - timedelta(hours=5))
    steam = steam.model_copy(update={"source_url": HttpUrl("https://steam-publisher.test/steam")})
    rss = rss.model_copy(update={"source_url": HttpUrl("https://gaming-news.test/rss")})
    with get_session(engine) as session:
        session.add_all([record(steam), record(rss)])

    report = analyze_7d(as_of=NOW, engine=engine)
    assert len(report.hotspots) == 1
    hotspot = report.hotspots[0]
    assert hotspot.source_count == 2
    assert len(hotspot.related_news) == 2
    assert hotspot.event_link_status == "cross_source_candidate"
    assert hotspot.consistency_score == 0  # Exact copied body is one conservative source unit.
    assert hotspot.trend_score is None and not hotspot.heat_evidence_sufficient
    assert set(hotspot.evidence_urls) == {str(steam.source_url), str(rss.source_url)}


def test_mock_and_real_runs_are_strictly_separate(engine):
    real = item(title="Patch notes", external_id="real")
    mock = item(title="[模拟讨论] 游戏攻略", content="攻略攻略", external_id="mock", is_mock=True)
    with get_session(engine) as session:
        session.add_all([record(real), record(mock)])

    real_report = analyze_7d(as_of=NOW, engine=engine)
    mock_report = analyze_7d(as_of=NOW, data_scope="mock", engine=engine)
    combined = analyze_7d(as_of=NOW, data_scope="all", engine=engine)
    assert all(not news.is_mock for hotspot in real_report.hotspots for news in hotspot.related_news)
    assert all(hotspot.is_mock_involved for hotspot in mock_report.hotspots)
    assert all(hotspot.is_mock_involved is any(news.is_mock for news in hotspot.related_news)
               for hotspot in combined.hotspots)
    assert mock_report.hotspots[0].trend_score is None
    assert any("本报告包含模拟数据" in notice for notice in combined.notices)


def test_opt_in_llm_cannot_replace_mock_rules_classification(engine, monkeypatch):
    mock = item(title="[模拟讨论] 游戏攻略", content="游戏攻略", external_id="mock", is_mock=True)
    with get_session(engine) as session:
        session.add(record(mock))
    report = analyze_hotspots({"window": "7d", "as_of": NOW, "data_scope": "mock"},
                              engine=engine, use_llm_classification=True)
    assert report.hotspots[0].classification.method == "rules"


def test_input_validation_and_missing_database_return_structured_issues(engine, tmp_path, monkeypatch):
    invalid = analyze_hotspots({"window": "48h"}, engine=engine)
    assert invalid.issue_count == 1 and invalid.issues[0].code == "invalid_query"
    from services import hotspot_service
    monkeypatch.setattr(hotspot_service, "query_fused_data", lambda *args, **kwargs: FusionResult(
        issues=[FusionIssue(code="database_error", message="SQLite error")]))
    broken = analyze_7d(as_of=NOW, engine=engine)
    assert broken.issue_count == 1 and broken.issues[0].code == "database_error"


def test_current_database_is_read_without_mutation_and_only_known_data_is_reported():
    path = PROJECT_ROOT / "data" / "gametrend.db"
    if not path.exists():
        pytest.skip("Existing local business database is not distributed")
    before = sha256(path.read_bytes()).hexdigest()
    report = analyze_30d(as_of=datetime(2026, 12, 6, 12, tzinfo=UTC),
                         data_scope="all", limit=2000)
    assert report.issue_count == 0
    assert report.input_count <= 130
    assert all(0 <= row.total_score <= 100 for row in report.hotspots)
    assert all(row.trend_score is None for row in report.hotspots)
    assert not report.heat_evidence_sufficient
    assert all(row.is_mock_involved == all(news.is_mock for news in row.related_news)
               for row in report.hotspots)
    assert sha256(path.read_bytes()).hexdigest() == before


def test_value_order_is_not_just_newest_first_and_id_is_stable_across_windows(engine):
    older = item(title="CS2 patch notes", content="Version update", external_id="older",
                 published=NOW-timedelta(hours=12))
    newer = item(title="Unclassified dispatch", content="Unclear subject", external_id="newer",
                 published=NOW-timedelta(hours=1))
    with get_session(engine) as session:
        session.add_all([record(newer), record(older)])
    daily = analyze_24h(engine=engine, as_of=NOW)
    weekly = analyze_7d(engine=engine, as_of=NOW)
    assert daily.hotspots[0].related_news[0].external_id == "older"
    assert daily.hotspots[0].total_score > daily.hotspots[1].total_score
    assert {row.hotspot_id for row in daily.hotspots} == {row.hotspot_id for row in weekly.hotspots}


def test_window_bounds_and_separate_publication_trends_do_not_fake_heat(engine):
    rows = [item(external_id="current-boundary", published=NOW-timedelta(days=7)),
            item(external_id="previous", published=NOW-timedelta(days=7, microseconds=1)),
            item(external_id="mock", is_mock=True, published=NOW-timedelta(days=2))]
    with get_session(engine) as session:
        session.add_all([record(row) for row in rows])
    report = analyze_7d(engine=engine, as_of=NOW, data_scope="all")
    assert report.input_count == 2 and report.previous_input_count == 1
    assert len(report.real_hotspots) == 1 and len(report.mock_hotspots) == 1
    assert [(row.is_mock, row.current_count, row.previous_count) for row in report.publication_windows] == [
        (False, 1, 1), (True, 1, 0)]
    assert all(row.trend_score is None for row in report.hotspots)
    assert [row.is_mock_involved for row in report.hotspots] == [False, True]


def test_event_grouping_requires_every_pair_and_preserves_all_records():
    rows = [item(source=f"Source-{index}", external_id=str(index)) for index in range(3)]
    def edge(left, right):
        return EventLink(left_index=left, right_index=right, is_mock=False,
                         title_similarity=1, content_similarity=0.9, evidence=["synthetic fixture"])
    chain = _record_groups(rows, [edge(0, 1), edge(1, 2)])
    assert sorted(len(group) for group, _ in chain) == [1, 2]
    clique = _record_groups(rows, [edge(0, 1), edge(1, 2), edge(0, 2)])
    assert len(clique) == 1 and len(clique[0][0]) == 3
    assert sorted(row.external_id for group, _ in chain for row in group) == ["0", "1", "2"]


def test_truncated_report_does_not_claim_complete_counts(engine):
    with get_session(engine) as session:
        session.add_all([record(item(external_id=str(index))) for index in range(3)])
    report = analyze_7d(engine=engine, as_of=NOW, limit=1)
    assert report.truncated and report.input_count == 1
    assert any("发布变化计数不完整" in notice for notice in report.notices)


def test_as_of_query_does_not_use_news_collected_after_that_time(engine):
    later_collection = item().model_copy(update={"collected_at": NOW+timedelta(days=1)})
    with get_session(engine) as session:
        session.add(record(later_collection))
    report = analyze_7d(engine=engine, as_of=NOW)
    assert report.input_count == 0 and report.hotspots == []


def test_report_rejects_foreign_evidence_or_mixed_mock_flags(engine):
    with get_session(engine) as session:
        session.add(record(item()))
    row = analyze_7d(engine=engine, as_of=NOW).hotspots[0]
    values = row.model_dump()
    with pytest.raises(ValidationError):
        Hotspot.model_validate(values | {"evidence_urls": ["https://foreign.test/fake"]})
    with pytest.raises(ValidationError):
        Hotspot.model_validate(values | {"is_mock_involved": True})


def test_scoring_errors_and_invalid_query_log_only_safe_details(engine, monkeypatch, caplog):
    from services import hotspot_service
    def fail(*args, **kwargs):
        raise RuntimeError("private-secret-fixture")
    monkeypatch.setattr(hotspot_service, "query_fused_data", fail)
    report = analyze_hotspots({"window": "7d"}, engine=engine)
    assert report.status == "failed" and report.issue_count == 1
    invalid = analyze_hotspots({"window": "private-secret-fixture"}, engine=engine)
    assert invalid.status == "failed"
    assert "private-secret-fixture" not in report.model_dump_json() + invalid.model_dump_json() + caplog.text
