"""Second review: event identity, missing evidence semantics and separate information/heat."""

from datetime import timedelta
from hashlib import sha256

import pytest
from pydantic import HttpUrl
from sqlalchemy import URL, create_engine

from analyzers.event_aggregator import event_association, find_event_associations
from analyzers.hotspot_analyzer import HotspotWeights, assess_hotspot_evidence, score_hotspot
from config import PROJECT_ROOT
from database.db import get_session, init_db
from database.models import ContentRecord
from services.data_fusion_service import fuse_content_items
from services.hotspot_service import analyze_hotspots
from tests.test_hotspot_analyzer import NOW, item


BODY = ("The named tournament features competitive teams and championship matches on the main stage. "
        "Players follow the schedule, teams, qualifying matches and broadcast details throughout the event.")


def row(key="a", title="PGC 2026: Survival Stage Day 1 is LIVE!", *, source="Steam", delta=0, body=BODY):
    return item(title=title, content=body, external_id=key, source=source,
                published=NOW-timedelta(days=4)+timedelta(hours=delta))


@pytest.fixture
def engine(tmp_path):
    active = create_engine(URL.create("sqlite", database=str(tmp_path/"hotspot-review.db")))
    init_db(active)
    yield active
    active.dispose()


def save(engine, rows):
    with get_session(engine) as session:
        for record in rows:
            values = record.model_dump()
            values["source_url"] = str(record.source_url) if record.source_url else None
            session.add(ContentRecord(**values))


def reviewed(rows, ratings=None, snapshots=None, weights=None):
    old = score_hotspot(rows, now=NOW, window=timedelta(days=7), is_mock=rows[0].is_mock,
                        source_reliability=ratings or {}, snapshots=snapshots, weights=weights)
    return assess_hotspot_evidence(rows, legacy=old, source_reliability=ratings or {})


def test_named_tournament_daily_updates_aggregate_same_source_but_preserve_all_sources(engine):
    rows = [row(str(i), f"PGC 2026: Survival Stage Day {i+1} is LIVE!", delta=24*i) for i in range(4)]
    save(engine, rows)
    report = analyze_hotspots({"window": "7d", "as_of": NOW}, engine=engine)
    assert report.status == "success" and len(report.hotspots) == 1
    hot = report.hotspots[0]
    assert len(hot.related_news) == 4 and hot.source_count == 1
    assert set(hot.evidence_urls) == {str(record.source_url) for record in rows}
    assert hot.aggregation_scope == "named_event_series" and hot.aggregation_confidence == 0.92
    assert len(hot.aggregation_evidence) == 6  # Complete pairwise, not single-link chaining.
    assert hot.reviewed_score.consistency_score is None
    assert hot.first_seen_at == min(record.collected_at for record in rows)
    assert hot.last_seen_at == max(record.collected_at for record in rows)


def test_same_version_multi_source_reports_aggregate_and_explain(engine):
    first = row("first", "7.42 Gameplay Update", body="Patch version changes matchmaking balance in ranked matches and adjusts hero items mechanics.")
    second = row("second", "Dota patch 7.42 gameplay report", source="Other newsroom", delta=8,
                 body="Matchmaking balance changes hero items mechanics. Ranked matches receive a gameplay patch and revised rules.")
    second = second.model_copy(update={"source_url": HttpUrl("https://independent.test/patch742")})
    save(engine, [first, second])
    report = analyze_hotspots({"window": "7d", "as_of": NOW}, engine=engine)
    assert len(report.hotspots) == 1
    hot = report.hotspots[0]
    assert len(hot.related_news) == hot.source_count == 2
    assert hot.aggregation_confidence == 0.88
    assert hot.reviewed_score.consistency_score is not None
    assert hot.reviewed_score.composite_score is None  # R and T still missing.
    assert "exact_version=7.42" in str(hot.aggregation_evidence)


@pytest.mark.parametrize("title,body,delta", [
    ("PGC 2027: Survival Stage Day 1 is LIVE!", BODY, 1),
    ("PGC 2026: Grand Final Day 1 is LIVE!", BODY, 1),
    ("PGC 2026: Survival Stage Day 1 is LIVE!", "An unrelated farming soundtrack release with quiet music and piano instruments.", 1),
    ("PGC 2026: Survival Stage Day 1 is LIVE!", BODY, 24*8),
    ("PGC 2026: Survival Stage Day 1 is LIVE!", "", 1),
])
def test_similar_tournament_titles_are_not_enough(title, body, delta):
    assert event_association(row(), row("other", title, body=body, delta=delta)) is None


@pytest.mark.parametrize("left,right", [
    ("7.42 Gameplay Update", "7.42a Gameplay Update"),
    ("Latest Update 11/17/2026", "Latest Update 11/18/2026"),
    ("Operation Summer tournament 2026", "Operation Winter tournament 2026"),
    ("Counter Strike 2 Update", "Counter Strike 2 Update"),
])
def test_generic_or_conflicting_patch_and_event_titles_stay_separate(left, right):
    a, b = row(title=left), row("other", right, delta=1)
    assert event_association(a, b) is None


def test_different_game_mock_and_type_are_hard_boundaries():
    a = row()
    for values in ({"game_name": "Dota 2", "app_id": 570}, {"is_mock": True}, {"source_type": "community"}, {"game_name": None}):
        b = a.model_copy(update=values | {"external_id": "other"})
        assert event_association(a, b) is None


def test_missing_publication_is_rejected_without_inventing_now():
    raw = row().model_dump()
    del raw["published_at"]
    result = fuse_content_items([raw, row("valid")])
    assert result.status == "partial_failure" and len(result.items) == 1
    assert result.items[0].published_at == row("valid").published_at
    assert result.issues[0].code == "invalid_record"


def test_single_source_absent_ratings_and_interactions_remain_unknown_not_zero():
    score = reviewed([row()])
    assert score.reliability_score is score.trend_score is score.consistency_score is None
    assert score.composite_score is score.information_value_score is score.player_heat_score is None
    assert score.heat_notice == "暂无真实热度数据"
    assert set(score.missing_metrics) == {"R", "T", "C"}
    assert score.information_evidence_coverage == pytest.approx(0.2/0.75, abs=0.0001)


def test_partially_configured_rating_is_unknown_not_zero_averaged():
    a, b = row(), row("other", source="Unknown")
    score = reviewed([a, b], ratings={"Steam": 80})
    assert score.reliability_score is None and score.information_value_score is None
    assert "至少一个来源" in score.evidence["R"]


def test_information_value_and_interaction_heat_are_separate():
    a = row(body="Patch matchmaking balance changes competitive hero items and ranked mechanics.")
    b = row("b", source="Reviewed publisher", body="Competitive matchmaking mechanics ranked items hero balance patch. A separately written comparison.")
    b = b.model_copy(update={"source_url": HttpUrl("https://independent.test/report")})
    score = reviewed([a, b], ratings={"Steam": 80, "Reviewed publisher": 70})
    assert score.reliability_score == 75 and score.consistency_score is not None
    assert score.information_value_score is not None and score.player_heat_score is None
    assert score.composite_score is None  # No real time-series for T.
    w = score.weights
    assert score.information_value_score == pytest.approx(round((w.alpha*75+w.gamma*score.consistency_score+
        w.delta*score.relevance_score)/(w.alpha+w.gamma+w.delta), 2))


def test_full_composite_keeps_original_configured_formula_when_evidence_exists():
    from analyzers.hotspot_analyzer import InteractionSnapshot
    a = row(body="Patch matchmaking balance changes competitive hero items and ranked mechanics.")
    b = row("b", source="Reviewed publisher", body="Competitive matchmaking mechanics ranked items hero balance patch. A separate comparison.")
    b = b.model_copy(update={"source_url": HttpUrl("https://independent.test/report")})
    snapshots = [InteractionSnapshot(source_name=record.source_name, external_id=record.external_id,
        source_url=record.source_url, is_mock=False, observed_at=at, like_count=n)
        for record in (a, b) for at, n in zip([NOW-timedelta(days=4), NOW-timedelta(days=2), NOW], [10, 20, 50])]
    score = reviewed([a, b], ratings={"Steam": 80, "Reviewed publisher": 70}, snapshots=snapshots)
    assert score.player_heat_score == pytest.approx(75)
    assert score.composite_score == round(0.3*score.reliability_score+0.25*score.trend_score+
                                         0.25*score.consistency_score+0.2*score.relevance_score, 2)


def test_exact_reprints_do_not_count_as_corroboration_and_more_copies_do_not_boost_G():
    first = row()
    copies = [row(str(i), source=f"Publisher {i}") for i in range(3)]
    assert reviewed(copies).consistency_score is None
    assert reviewed(copies).relevance_score == reviewed([first]).relevance_score


def test_relevance_is_graded_and_does_not_award_game_appid_an_automatic_100():
    generic = item(title="Dispatch", content="Nothing specific here.")
    topical = item(title="CS2 Patch notes", content="Matchmaking balance update and weapon changes.")
    g1, g2 = reviewed([generic]).relevance_score, reviewed([topical]).relevance_score
    assert 0 <= g1 < g2 <= 100 and g1 != 100
    assert reviewed([topical.model_copy(update={"app_id": None})]).relevance_score == g2


def test_real_database_aggregation_preserves_every_news_and_does_not_create_heat():
    path = PROJECT_ROOT/"data/gametrend.db"
    if not path.exists():
        pytest.skip("Existing business DB not distributed")
    before = sha256(path.read_bytes()).hexdigest()
    from datetime import UTC, datetime
    from sqlalchemy import select
    as_of = datetime(2026, 12, 7, 12, tzinfo=UTC)
    active = create_engine(URL.create("sqlite", database=str(path)))
    with get_session(active) as session:
        expected = session.scalars(select(ContentRecord).where(ContentRecord.is_mock.is_(False),
            ContentRecord.published_at >= as_of-timedelta(days=30), ContentRecord.published_at <= as_of,
            ContentRecord.collected_at <= as_of)).all()
        expected_urls = {record.source_url for record in expected}
        expected_series_urls = {record.source_url for record in expected
                                if record.game_name == "PUBG" and record.title.startswith("PGC 2026: Survival Stage Day ")}
    active.dispose()
    report = analyze_hotspots({"window": "30d", "as_of": "2026-12-07T12:00:00Z", "limit": 2000})
    # The user's live SQLite may receive new collections during acceptance; compare
    # actual source records instead of treating the old 37/4 snapshot as immutable.
    assert report.status == "success" and report.input_count == len(expected_urls)
    assert len(report.hotspots) < report.input_count
    assert sum(len(row.related_news) for row in report.hotspots) == report.input_count
    assert all(row.reviewed_score.player_heat_score is None for row in report.hotspots)
    assert {url for row in report.hotspots for url in row.evidence_urls} == expected_urls
    pgc = next(row for row in report.hotspots if row.aggregation_scope == "named_event_series")
    assert len(pgc.related_news) == len(pgc.evidence_urls) == len(expected_series_urls)
    assert set(pgc.evidence_urls) == expected_series_urls
    assert sha256(path.read_bytes()).hexdigest() == before


def test_ranking_displays_reviewed_unknown_metrics_and_refuses_fake_heat_board():
    from tests.test_dashboard import open_page, element
    at = open_page("hotspots")
    assert not at.exception
    if at.dataframe:
        columns = at.dataframe[0].value
        assert {"关联资讯数", "来源数", "首次发现（上海）", "最近更新（上海）", "综合评分",
                "信息价值", "信息证据覆盖", "玩家热度", "聚合置信度"}.issubset(columns)
        assert set(columns["综合评分"]) == {"证据不足"}
        assert set(columns["一致性"]) == {"证据不足"}
    element(at.radio, "wb_rank_scoring").set_value("玩家热度").run()
    assert not at.exception and len(at.dataframe) == 0
    assert any("暂无真实热度数据" in message.value for message in at.info)


def test_missing_database_publication_is_reported_not_defaulted(engine):
    from sqlalchemy import text
    save(engine, [row()])
    with engine.begin() as connection:
        connection.execute(text("UPDATE content_items SET published_at=''"))
    report = analyze_hotspots({"as_of": NOW}, engine=engine)
    assert report.status == "failed" and report.hotspots == [] and report.issues


def test_positive_weight_information_missingness_is_not_renormalized_into_a_high_score():
    scores = reviewed([row()], weights=HotspotWeights(alpha=0.3, beta=0.25, gamma=0.25, delta=0.2))
    assert scores.relevance_score > 0
    assert scores.information_value_score is None and scores.composite_score is None
    assert "不填零" in scores.evidence["S"]
