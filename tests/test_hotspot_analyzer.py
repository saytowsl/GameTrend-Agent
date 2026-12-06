"""Offline topic and scoring tests; any interaction snapshots are explicitly synthetic fixtures."""

from datetime import UTC, datetime, timedelta
import re
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from analyzers.hotspot_analyzer import (
    HotspotWeights,
    InteractionSnapshot,
    classify_topic,
    interaction_trend,
    score_evidence_summary,
    score_hotspot,
    source_unit_count,
)
from config import Settings, get_settings
from utils.normalizer import ContentItem


NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)


def item(*, title="CS2 version update", content="Developers publish patch notes for a new version.",
         source="Steam", external_id="item-1", published=NOW - timedelta(hours=1),
         is_mock=False, likes=None, comments=None, game="CS2"):
    if is_mock:
        source = "模拟社区（合成数据）"
    host = re.sub(r"[^a-z0-9-]+", "-", source.casefold()).strip("-") or "unknown"
    return ContentItem(
        source_name=source, external_id=external_id,
        source_url=f"https://{host}.example.test/{external_id}" if not is_mock else None,
        title=title, content=content, game_name=game, app_id=730 if game == "CS2" else None,
        source_type="community" if is_mock else "news",
        like_count=(likes if likes is not None else 12) if is_mock else likes,
        comment_count=(comments if comments is not None else 2) if is_mock else comments,
        topic_category="版本更新" if is_mock else None,
        sentiment="neutral" if is_mock else None,
        published_at=published, collected_at=published + timedelta(minutes=10), is_mock=is_mock,
    )


@pytest.mark.parametrize(("title", "content", "expected"), [
    ("Patch notes", "new version", "版本更新"),
    ("Release date", "game launch", "新游戏发布"),
    ("In-game event rewards", "limited-time event", "游戏活动"),
    ("Character rework", "weapon changes", "角色或装备调整"),
    ("Balance changes", "nerf and buff", "游戏平衡性"),
    ("Player feedback", "community feedback", "玩家反馈"),
    ("Tournament results", "esports championship", "游戏赛事"),
    ("Build guide", "walkthrough strategy", "游戏攻略"),
    ("Season pass shop", "monetization", "游戏运营活动"),
    ("Unrelated server notice", "No game subject", "其他"),
])
def test_classifies_all_ten_topic_categories(title, content, expected):
    result = classify_topic(item(title=title, content=content))
    assert result.topic_category == expected
    assert result.method == "rules"
    assert 0 <= result.confidence <= 1


def test_english_keywords_use_word_boundaries_to_reduce_false_matches():
    result = classify_topic(item(title="A release of server keys", content="A public backend article."))
    assert result.topic_category == "其他"


def test_llm_is_opt_in_mock_safe_and_falls_back_to_rules():
    raw = item(title="Ambiguous article", content="No configured topic words here.")
    result = classify_topic(raw, use_llm=True, llm_result=Mock(status="error", analysis=None))
    assert result.topic_category == "其他" and result.method == "rules"
    synthetic = item(title="Patch notes", is_mock=True)
    mocked_llm = Mock(status="success", eligible_for_real_analysis=True,
                      analysis=Mock(topic_category="版本更新"), input_id="item-1",
                      input_evidence_urls=["https://example.test/item-1"])
    result = classify_topic(synthetic, use_llm=True, llm_result=mocked_llm)
    assert result.topic_category == "版本更新"
    assert result.method == "rules"  # LLM cannot turn simulated content into a real analysis.


def test_weights_come_from_configuration_and_validate_sum(monkeypatch):
    settings = Settings(hotspot_weight_alpha=0.4, hotspot_weight_beta=0.2,
                        hotspot_weight_gamma=0.2, hotspot_weight_delta=0.2,
                        hotspot_source_reliability={"Steam": 80})
    assert HotspotWeights.from_settings(settings).model_dump() == {
        "alpha": 0.4, "beta": 0.2, "gamma": 0.2, "delta": 0.2,
    }
    with pytest.raises(ValidationError):
        Settings(hotspot_weight_alpha=0.5)
    get_settings.cache_clear()
    monkeypatch.setenv("HOTSPOT_WEIGHT_ALPHA", "0.4")
    monkeypatch.setenv("HOTSPOT_WEIGHT_BETA", "0.2")
    monkeypatch.setenv("HOTSPOT_WEIGHT_GAMMA", "0.2")
    monkeypatch.setenv("HOTSPOT_WEIGHT_DELTA", "0.2")
    monkeypatch.setenv("HOTSPOT_SOURCE_RELIABILITY", '{"Steam":80,"Unknown":0}')
    try:
        config = get_settings()
        assert HotspotWeights.from_settings(config).alpha == 0.4
        assert config.hotspot_source_reliability == {"Steam": 80, "Unknown": 0}
    finally:
        get_settings.cache_clear()


def test_missing_data_contributes_zero_without_reweighting_or_fake_trend():
    row = item(likes=None, comments=None)
    weights = HotspotWeights(alpha=0.4, beta=0.3, gamma=0.1, delta=0.2)
    result = score_hotspot([row], now=NOW, window=timedelta(days=7), is_mock=False,
                           weights=weights, source_reliability={})
    assert result.reliability_score is None
    assert result.trend_score is None
    assert result.consistency_score == 0
    assert result.relevance_score == 100
    assert result.total_score == 20
    assert result.confidence == "low" and not result.heat_evidence_sufficient
    assert result.score_evidence.missing_metrics == ["reliability", "trend"]
    assert "热度证据不足" in result.score_evidence.trend
    summary = score_evidence_summary(result)
    assert summary["scores"]["S"] == 20
    assert summary["formula"].startswith("S=alpha*R")


def test_reliability_unconfigured_sources_contribute_zero_not_high():
    rows = [item(), item(source="Unknown source", external_id="other")]
    result = score_hotspot(rows, now=NOW, window=timedelta(days=1), is_mock=False,
                           weights=HotspotWeights(alpha=1, beta=0, gamma=0, delta=0),
                           source_reliability={"Steam": 80}, independent_source_count=2)
    assert result.reliability_score == 40
    assert result.consistency_score == 0  # Same parent host is not independent corroboration.
    assert "未配置来源按 0" in result.score_evidence.reliability


def test_interaction_trend_requires_three_real_snapshots_and_uses_deltas():
    window = timedelta(days=7)
    row = item(published=NOW - timedelta(days=6))
    times = [NOW - timedelta(days=6), NOW - timedelta(days=3), NOW]
    snapshots = [InteractionSnapshot(source_name=row.source_name, external_id=row.external_id,
        observed_at=at, source_url=str(row.source_url), is_mock=False, like_count=count, comment_count=0)
        for at, count in zip(times, (10, 20, 50), strict=True)]
    score, evidence = interaction_trend([row], snapshots, now=NOW, window=window, is_mock=False)
    assert score == pytest.approx(75)
    assert "前段互动速率" in evidence and "后段互动速率" in evidence
    assert "互动次数不是独立玩家人数" in evidence


def test_trend_rejects_incomplete_mock_or_nonmonotonic_snapshots():
    window = timedelta(days=1)
    row = item()
    row = item(published=NOW - timedelta(hours=36))
    times = [NOW - timedelta(hours=36), NOW - timedelta(hours=18), NOW]
    snapshots = [InteractionSnapshot(source_name=row.source_name, external_id=row.external_id,
        observed_at=at, source_url=str(row.source_url), is_mock=False, like_count=count)
        for at, count in zip(times, (10, 5, 20), strict=True)]
    score, _ = interaction_trend([row], snapshots, now=NOW, window=window, is_mock=False)
    assert score is None
    with pytest.raises(ValidationError):
        InteractionSnapshot(source_name="Steam", external_id="id", observed_at=NOW,
                            source_url=None, is_mock=False, like_count=1)
    missing, _ = interaction_trend([row], snapshots[:2], now=NOW, window=window, is_mock=False)
    assert missing is None


def test_score_rejects_mixed_provenance_and_invalid_reliability():
    with pytest.raises(ValueError):
        score_hotspot([item(), item(is_mock=True)], now=NOW, window=timedelta(days=1), is_mock=False)
    with pytest.raises(ValueError):
        score_hotspot([item()], now=NOW, window=timedelta(days=1), is_mock=False,
                      source_reliability={"Steam": 101})


@pytest.mark.parametrize("changes", [
    {"hotspot_source_reliability": {"Steam": True}},
    {"hotspot_source_reliability": {"Steam": 100.0}},
    {"hotspot_source_reliability": {"Steam": 101}},
    {"hotspot_source_reliability": {"Steam": -1}},
    {"hotspot_source_reliability": {" ": 50}},
    {"hotspot_source_reliability": "not-json"},
    {"hotspot_weight_alpha": float("nan")},
])
def test_scoring_configuration_rejects_invalid_or_coerced_values(changes):
    with pytest.raises(ValidationError):
        Settings(**changes)


def test_no_baseline_no_observations_and_snapshot_count_resets_mean_unknown():
    row = item(published=NOW - timedelta(days=1), likes=999, comments=999)
    # Single cumulative values must not be used as a trajectory.
    result = score_hotspot([row], now=NOW, window=timedelta(days=1), is_mock=False,
                           source_reliability={})
    assert result.trend_score is None
    snapshots = [InteractionSnapshot(source_name=row.source_name, external_id=row.external_id,
        observed_at=at, source_url=row.source_url, is_mock=False, like_count=count)
        for at, count in zip([NOW-timedelta(days=1), NOW-timedelta(hours=12), NOW], (10, 5, 20), strict=True)]
    score, _ = interaction_trend([row], snapshots, now=NOW, window=timedelta(days=1), is_mock=False)
    assert score is None


@pytest.mark.parametrize("counts,expected", [((10, 20, 30), 50), ((10, 40, 50), 25),
                                            ((10, 10, 20), 100), ((10, 20, 20), 0),
                                            ((10, 10, 10), None)])
def test_trend_normalization_and_no_growth_ambiguity(counts, expected):
    row = item(published=NOW-timedelta(days=1))
    snapshots = [InteractionSnapshot(source_name=row.source_name, external_id=row.external_id,
        observed_at=at, source_url=row.source_url, is_mock=False, like_count=count)
        for at, count in zip([NOW-timedelta(days=1), NOW-timedelta(hours=12), NOW], counts, strict=True)]
    result = score_hotspot([row], now=NOW, window=timedelta(days=1), is_mock=False,
                           source_reliability={"Steam": 80}, snapshots=snapshots)
    assert result.trend_score == expected
    assert result.heat_evidence_sufficient is (expected is not None)
    assert result.total_score == round(0.3*80 + 0.25*(expected or 0) + 0.2*100, 2)


def test_mock_interaction_trajectory_is_only_a_mock_demonstration():
    row = item(is_mock=True, published=NOW-timedelta(days=1))
    snapshots = [InteractionSnapshot(source_name=row.source_name, external_id=row.external_id,
        observed_at=at, source_url=None, is_mock=True, like_count=count)
        for at, count in zip([NOW-timedelta(days=1), NOW-timedelta(hours=12), NOW], (1, 2, 4), strict=True)]
    result = score_hotspot([row], now=NOW, window=timedelta(days=1), is_mock=True,
                           source_reliability={}, snapshots=snapshots)
    assert result.trend_score == pytest.approx(100*2/3)
    assert not result.heat_evidence_sufficient and result.confidence == "low"
    assert "模拟互动演示" in result.score_evidence.trend
    real = item(published=NOW-timedelta(days=1))
    real_score = score_hotspot([real], now=NOW, window=timedelta(days=1), is_mock=False,
                               snapshots=snapshots, source_reliability={})
    assert real_score.trend_score is None


def test_corrobation_uses_domains_and_bodies_instead_of_just_source_labels():
    from pydantic import HttpUrl

    a = item()
    b = item(source="Different label", external_id="other")
    assert source_unit_count([a, b]) == 1  # Same parent domain.
    b = b.model_copy(update={"source_url": HttpUrl("https://different-publisher.test/other")})
    assert source_unit_count([a, b]) == 2  # Short body, separate source and host.
    body = "A copied full press release about the tournament and map rollout. " * 4
    assert source_unit_count([a.model_copy(update={"content": body}), b.model_copy(update={"content": body})]) == 1
    score = score_hotspot([a, b], now=NOW, window=timedelta(days=1), is_mock=False,
                          source_reliability={}, independent_source_count=2)
    assert score.consistency_score == 50


def test_llm_exception_does_not_discard_working_rules(monkeypatch, caplog):
    from analyzers import llm_analyzer

    def fail(_):
        raise RuntimeError("sensitive-fixture-must-not-be-logged")
    monkeypatch.setattr(llm_analyzer, "analyze_game_news", fail)
    result = classify_topic(item(), use_llm=True)
    assert result.topic_category == "版本更新" and result.method == "rules"
    assert "sensitive-fixture" not in caplog.text


def test_llm_semantic_supplement_checks_input_id_and_url():
    from analyzers.llm_analyzer import AnalysisResult, validate_analysis_output

    raw = item(title="Ambiguous heading", content="No known words.")
    payload = {
        "summary": "输入新闻提到：输入内容的简要概括。", "topic_category": "游戏攻略", "game_name": "CS2",
        "player_concerns": ["可能：玩家关注内容的使用方式。"], "community_relevance": 50,
        "growth_ideas": ["建议：整理说明。", "建议：设计问答。", "建议：验证需求。"],
        "evidence_urls": [str(raw.source_url)], "uncertainty": "不确定性：只有单条输入，未经独立验证。",
    }
    analysis = validate_analysis_output(payload, raw)
    response = AnalysisResult(status="success", mode="llm", analysis=analysis, is_mock=False,
                              input_id=raw.external_id, input_evidence_urls=[raw.source_url])
    result = classify_topic(raw, use_llm=True, llm_result=response)
    assert result.topic_category == "游戏攻略" and result.method == "llm"
    wrong = response.model_copy(update={"input_id": "other-id"})
    assert classify_topic(raw, use_llm=True, llm_result=wrong).topic_category == "其他"


def test_all_four_components_match_documented_synthetic_calculation():
    from pydantic import HttpUrl

    first = item(published=NOW-timedelta(days=6))
    second = item(source="Reviewed fixture publisher", external_id="second",
                  content="A second short input about patch notes.", published=NOW-timedelta(days=6))
    second = second.model_copy(update={"source_url": HttpUrl("https://independent-fixture.test/second")})
    snapshots = [InteractionSnapshot(source_name=row.source_name, external_id=row.external_id,
        observed_at=at, source_url=row.source_url, is_mock=False, like_count=count)
        for row in (first, second)
        for at, count in zip([NOW-timedelta(days=6), NOW-timedelta(days=3), NOW], (10, 20, 50), strict=True)]
    result = score_hotspot([first, second], now=NOW, window=timedelta(days=7), is_mock=False,
        weights=HotspotWeights(alpha=0.3, beta=0.25, gamma=0.25, delta=0.2), snapshots=snapshots,
        source_reliability={"Steam": 80, "Reviewed fixture publisher": 80}, independent_source_count=2)
    assert result.reliability_score == 80
    assert result.trend_score == pytest.approx(75)
    assert result.consistency_score == 50
    assert result.relevance_score == 100
    assert result.total_score == 75.25
    assert result.confidence == "medium" and result.heat_evidence_sufficient
