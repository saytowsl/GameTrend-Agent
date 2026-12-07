"""Evidence gates for exploratory ideas, independent of player popularity scores."""

from pydantic import BaseModel, Field

from analyzers.relevance_analyzer import assess_news_relevance


class GrowthQualityCheck(BaseModel):
    conditions: dict[str, bool]
    eligible_hotspot_ids: list[str]
    excluded_hotspot_ids: list[str]
    relevance_score: float | None = Field(default=None, ge=0, le=100)
    relevance_confidence: float | None = Field(default=None, ge=0, le=1)
    has_real_player_feedback: bool
    exploratory_only: bool = True
    reasons: list[str]
    evidence_urls: list[str]


def check_growth_quality(hotspots, insight=None) -> GrowthQualityCheck:
    """A source can support a bounded topic; it cannot prove demand or campaign impact."""
    eligible, excluded, assessments, urls = [], [], [], set()
    reasons = []
    for hot in hotspots:
        reviews = [assess_news_relevance(article) for article in hot.related_news]
        evidence = bool(hot.related_news) and all(
            article.title.strip() and article.content.strip() and article.game_name == hot.game_name and article.is_mock == hot.is_mock_involved
            and (article.is_mock or article.source_url) for article in hot.related_news)
        if not evidence or any(review.status == "low" for review in reviews):
            excluded.append(hot.hotspot_id)
            reasons.append(f"热点 {hot.hotspot_id}：低相关性、游戏不匹配或原始证据不完整，不参与创意。")
            continue
        eligible.append(hot.hotspot_id)
        assessments.extend(reviews)
        urls.update(hot.evidence_urls)
        if any(review.status == "review" for review in reviews):
            reasons.append(f"热点 {hot.hotspot_id}：资讯上下文待人工确认，只允许假设性选题。")
        if len(hot.related_news) == 1 or hot.source_count == 1:
            reasons.append(f"热点 {hot.hotspot_id}：单条或单来源，缺少独立印证；仅支持探索性选题。")
    real_feedback = bool(insight and not insight.is_mock and insight.input_comments)
    if not real_feedback:
        reasons.append("没有已校验的真实玩家反馈；玩家需求必须标注为假设，不得声称玩家存在该需求。")
    if not eligible:
        reasons.append("没有满足 A/B/C 的有效相关热点，不生成确定性运营方案。")
    if not eligible and insight:
        reasons.append("仅保留已校验评论支持的探索性选题；这不代表 A/B/C 热点条件已满足。")
    if insight:
        urls.update(str(comment.original.source_url) for comment in insight.input_comments if comment.original.source_url)
    scores = [review.score for review in assessments]
    return GrowthQualityCheck(conditions={"A_valid_hotspot": bool(eligible),
        "B_target_game_related": bool(eligible) and all(review.status == "relevant" for review in assessments),
        "C_original_evidence": bool(eligible), "D_real_feedback_or_explicit_hypothesis": True},
        eligible_hotspot_ids=eligible, excluded_hotspot_ids=excluded,
        relevance_score=(round(sum(scores)/len(scores), 2) if scores and all(score is not None for score in scores) else None),
        relevance_confidence=min((review.confidence for review in assessments), default=None),
        has_real_player_feedback=real_feedback, reasons=list(dict.fromkeys(reasons)), evidence_urls=sorted(urls))
