"""Build evidence-backed hotspot candidates from the unified SQLite data view."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import logging
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, computed_field, model_validator
from sqlalchemy.engine import Engine

from analyzers.hotspot_analyzer import (
    InteractionSnapshot,
    ScoreEvidence,
    TopicClassification,
    classify_topic,
    score_hotspot,
    ReviewedHotspotScore,
    assess_hotspot_evidence,
)
from analyzers.event_aggregator import find_event_associations, series_key
from analyzers.relevance_analyzer import NewsRelevance, assess_news_relevance
from services.data_fusion_service import FusionIssue, EventLink, query_fused_data
from utils.normalizer import ContentItem

logger = logging.getLogger(__name__)
WINDOWS: dict[str, timedelta] = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}


class HotspotQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    window: Literal["24h", "7d", "30d"] = "7d"
    game_name: str | None = Field(default=None, min_length=1)
    data_scope: Literal["real", "mock", "all"] = "real"
    as_of: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    limit: int = Field(default=500, ge=1, le=2000, strict=True)


class RelatedNews(BaseModel):
    external_id: str
    title: str
    content: str
    game_name: str | None
    source_type: str
    source_name: str
    source_url: str | None
    published_at: AwareDatetime
    collected_at: AwareDatetime
    is_mock: bool = Field(strict=True)


class Hotspot(BaseModel):
    hotspot_id: str
    hotspot_title: str
    game_name: str | None
    topic_category: str
    related_news: list[RelatedNews]
    source_count: int = Field(ge=1)
    first_seen_at: AwareDatetime
    last_seen_at: AwareDatetime
    reliability_score: float | None = Field(ge=0, le=100, description="Legacy v1 compatibility field; use reviewed_score for ranking")
    trend_score: float | None = Field(default=None, ge=0, le=100)
    consistency_score: float | None = Field(default=None, ge=0, le=100)
    relevance_score: float = Field(ge=0, le=100)
    total_score: float = Field(ge=0, le=100, description="Legacy v1 zero-contribution sum, not the current ranking score")
    evidence_urls: list[str] = Field(default_factory=list)
    is_mock_involved: bool = Field(strict=True)
    confidence: Literal["low", "medium", "high"]
    heat_evidence_sufficient: bool
    trend_evidence: str
    score_evidence: ScoreEvidence
    publication_current_count: int = Field(ge=0)
    window: Literal["24h", "7d", "30d"]
    as_of: AwareDatetime
    classification: TopicClassification
    event_link_status: Literal["single_source", "cross_source_candidate"]
    reviewed_score: ReviewedHotspotScore | None = None
    aggregation_confidence: float | None = Field(default=None, ge=0, le=1)
    aggregation_evidence: list[dict] = Field(default_factory=list)
    aggregation_scope: str = "single_record"
    scoring_contract: str = "legacy_v1 compatibility fields; ranking uses reviewed_score evidence_v2"
    news_relevance: list[NewsRelevance] = Field(default_factory=list)
    contextual_relevance_score: float | None = Field(default=None, ge=0, le=100)
    relevance_confidence: float | None = Field(default=None, ge=0, le=1)
    core_eligible: bool = True
    relevance_review_required: bool = True

    @model_validator(mode="after")
    def validate_provenance(self):
        if not self.related_news or any(row.is_mock != self.is_mock_involved for row in self.related_news):
            raise ValueError("热点不能混合真实与模拟记录")
        urls = {row.source_url for row in self.related_news if row.source_url}
        if set(self.evidence_urls) != urls:
            raise ValueError("证据链接必须来自关联输入")
        if self.source_count != len({row.source_name for row in self.related_news}):
            raise ValueError("来源数量必须与关联输入一致")
        return self


class HotspotReport(BaseModel):
    window: Literal["24h", "7d", "30d"]
    as_of: AwareDatetime
    data_scope: Literal["real", "mock", "all"]
    hotspots: list[Hotspot] = Field(default_factory=list)
    input_count: int = 0
    previous_input_count: int = 0
    publication_change: int = 0
    truncated: bool = False
    issue_count: int = 0
    issues: list[FusionIssue] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)
    publication_windows: list["PublicationWindow"] = Field(default_factory=list)

    @computed_field
    @property
    def real_hotspots(self) -> list[Hotspot]:
        return [row for row in self.hotspots if not row.is_mock_involved]

    @computed_field
    @property
    def mock_hotspots(self) -> list[Hotspot]:
        return [row for row in self.hotspots if row.is_mock_involved]

    @computed_field
    @property
    def status(self) -> str:
        if self.issues:
            return "partial_failure" if self.hotspots else "failed"
        return "success"

    @computed_field
    @property
    def heat_evidence_sufficient(self) -> bool:
        return any(row.heat_evidence_sufficient and not row.is_mock_involved for row in self.hotspots)

    @computed_field
    @property
    def ranking_basis(self) -> str:
        return ("优先按证据完整的信息价值评分排列；证据不足时仅按已知社区相关性辅助浏览并明确标记，"
                "不生成真实热度榜。total_score 等旧字段保留兼容，榜单使用 reviewed_score。")


class PublicationWindow(BaseModel):
    is_mock: bool = Field(strict=True)
    topic_category: str
    current_count: int = Field(ge=0)
    previous_count: int = Field(ge=0)
    change: int
    meaning: str = "仅是所选数据库内的资讯发布时间分布，不是玩家热度或完整网络趋势。"


def _record_groups(items: list[ContentItem], links: list[EventLink]) -> list[tuple[list[ContentItem], bool]]:
    """Complete-link grouping: every member pair must have direct event evidence."""
    pairs = sorted(links, key=lambda edge: (-(edge.title_similarity + edge.content_similarity),
                                            edge.left_index, edge.right_index))
    connected = {frozenset((edge.left_index, edge.right_index)) for edge in pairs}
    groups: list[list[int]] = [[index] for index in range(len(items))]
    for edge in pairs:
        if not 0 <= edge.left_index < len(items) or not 0 <= edge.right_index < len(items):
            continue
        left = next(group for group in groups if edge.left_index in group)
        right = next(group for group in groups if edge.right_index in group)
        if left is right:
            continue
        if all(frozenset((a, b)) in connected and items[a].is_mock == items[b].is_mock
               for a in left for b in right):
            left.extend(right)
            groups.remove(right)
    return [([items[index] for index in group], len(group) > 1) for group in groups]


def _identity(item: ContentItem) -> str:
    return json.dumps([item.is_mock, item.source_type, item.game_name, item.app_id,
                       str(item.source_url) if item.source_url else None,
                       item.source_name, item.external_id], ensure_ascii=False)


def _build_hotspot(items: list[ContentItem], *, window: str, as_of: datetime,
                   event_candidate: bool, snapshots: list[InteractionSnapshot],
                   use_llm_classification: bool) -> Hotspot:
    ordered = sorted(items, key=lambda item: (item.published_at, item.source_name, item.external_id))
    categories = [classify_topic(item, use_llm=use_llm_classification) for item in ordered]
    counts: dict[str, int] = {}
    for category in categories:
        counts[category.topic_category] = counts.get(category.topic_category, 0) + 1
    chosen_category = min(counts, key=lambda value: (-counts[value], value))
    selected_classifications = [row for row in categories if row.topic_category == chosen_category]
    confidence = sum(row.confidence for row in selected_classifications) / len(selected_classifications)
    classification = TopicClassification(
        topic_category=chosen_category, confidence=confidence,
        method="rules" if all(row.method == "rules" for row in selected_classifications) else "rules+llm",
        matched_keywords=sorted({keyword for row in selected_classifications for keyword in row.matched_keywords}),
        evidence="；".join(sorted({row.evidence for row in selected_classifications})),
    )
    topic_items = [item.model_copy(update={"topic_category": chosen_category}) for item in ordered]
    mock = all(item.is_mock for item in items)
    sources = sorted({item.source_name for item in items})
    score = score_hotspot(
        topic_items, now=as_of, window=WINDOWS[window], is_mock=mock, snapshots=snapshots,
        classification=classification, independent_source_count=len(sources) if event_candidate else 1,
    )
    reviewed = assess_hotspot_evidence(ordered, legacy=score)
    relevance = [assess_news_relevance(item) for item in ordered]
    relevance_scores = [entry.score for entry in relevance if entry.score is not None]
    ids = "\n".join(sorted(_identity(item) for item in items))
    hotspot_id = sha256(ids.encode("utf-8")).hexdigest()[:20]
    title = max(ordered, key=lambda item: (len(item.title), item.published_at)).title
    related = [RelatedNews(
        external_id=item.external_id, title=item.title, content=item.content, game_name=item.game_name,
        source_type=item.source_type, source_name=item.source_name,
        source_url=str(item.source_url) if item.source_url else None,
        published_at=item.published_at, collected_at=item.collected_at, is_mock=item.is_mock,
    ) for item in ordered]
    urls = sorted({str(item.source_url) for item in ordered if item.source_url is not None})
    return Hotspot(
        hotspot_id=hotspot_id, hotspot_title=title, game_name=ordered[0].game_name,
        topic_category=chosen_category, related_news=related, source_count=len(sources),
        first_seen_at=min(item.collected_at for item in ordered),
        last_seen_at=max(item.collected_at for item in ordered),
        reliability_score=score.reliability_score, trend_score=score.trend_score,
        consistency_score=score.consistency_score, relevance_score=score.relevance_score,
        total_score=score.total_score, evidence_urls=urls,
        is_mock_involved=any(item.is_mock for item in ordered), confidence=score.confidence,
        heat_evidence_sufficient=score.heat_evidence_sufficient,
        trend_evidence=score.score_evidence.trend,
        score_evidence=score.score_evidence,
        publication_current_count=len(ordered),
        window=window, as_of=as_of,
        classification=classification,
        event_link_status="cross_source_candidate" if event_candidate else "single_source",
        reviewed_score=reviewed,
        news_relevance=relevance,
        contextual_relevance_score=(round(sum(relevance_scores)/len(relevance), 2)
                                    if len(relevance_scores) == len(relevance) else None),
        relevance_confidence=min(entry.confidence for entry in relevance),
        core_eligible=all(entry.core_eligible for entry in relevance),
        relevance_review_required=any(entry.status == "review" for entry in relevance),
    )


def _analyze_hotspots(
    query: HotspotQuery | dict | None = None, *, engine: Engine | None = None,
    interaction_snapshots: list[InteractionSnapshot] | None = None,
    use_llm_classification: bool = False,
) -> HotspotReport:
    """Analyze a selected window using real records by default and no network by default."""
    try:
        options = HotspotQuery.model_validate(query.model_dump() if isinstance(query, HotspotQuery)
                                              else ({} if query is None else query))
    except Exception as error:
        logger.error("热点查询参数无效 type=%s", type(error).__name__)
        return HotspotReport(window="7d", as_of=datetime.now(UTC), data_scope="real", issue_count=1,
                             issues=[FusionIssue(code="invalid_query", message="热点查询参数无效，请检查时间窗口、时区和游戏名称。")])
    window = WINDOWS[options.window]
    # Pull 2W so two-window interaction snapshots can be compared; only W is ranked as current.
    fused = query_fused_data({
        "game_name": options.game_name, "data_scope": options.data_scope,
        "published_from": options.as_of - 2 * window, "published_to": options.as_of,
        "limit": options.limit,
    }, engine=engine)
    if fused.status == "failed":
        return HotspotReport(window=options.window, as_of=options.as_of, data_scope=options.data_scope,
                             input_count=fused.matched_count, issue_count=len(fused.issues), issues=fused.issues)
    current_start = options.as_of - window
    observed = [item for item in fused.items if item.collected_at <= options.as_of]
    current = [item for item in observed if current_start <= item.published_at <= options.as_of]
    previous = [item for item in observed if options.as_of - 2 * window <= item.published_at < current_start]
    # Keep the existing fusion contract unchanged. Hotspot aggregation adds named/versioned
    # event rules, including same-source daily coverage; record deduplication is still separate.
    visible_current = current
    # Retain every event candidate in the report; relevance controls core presentation and
    # downstream eligibility, not the legacy grouping/record-preservation contract.
    new_links = find_event_associations(visible_current)
    groups = _record_groups(visible_current, new_links)
    hotspots = []
    llm_remaining = 20
    for group, linked in groups:
        enable_semantic = use_llm_classification and llm_remaining >= len(group) and not group[0].is_mock
        if enable_semantic:
            llm_remaining -= len(group)
        built = _build_hotspot(group, window=options.window, as_of=options.as_of,
            event_candidate=linked, snapshots=interaction_snapshots or [],
            use_llm_classification=enable_semantic)
        members = {_identity(item) for item in group}
        grouped_edges = [edge for edge in new_links
                         if _identity(visible_current[edge.left_index]) in members
                         and _identity(visible_current[edge.right_index]) in members]
        built.aggregation_confidence = min((edge.aggregation_confidence for edge in grouped_edges), default=None)
        built.aggregation_evidence = [{
            "left_external_id": visible_current[edge.left_index].external_id,
            "right_external_id": visible_current[edge.right_index].external_id,
            "confidence": edge.aggregation_confidence, "evidence": edge.evidence,
        } for edge in grouped_edges]
        built.aggregation_scope = ("named_event_series" if any("daily_updates_of_one_named_series" in edge.evidence for edge in grouped_edges)
                                   else "event_candidate" if linked else "single_record")
        if built.aggregation_scope == "named_event_series":
            series = series_key(group[0])
            built.hotspot_title = f"{series[0].upper()} {series[1]} · {series[2]}（赛事系列报道）"
        hotspots.append(built)
    publication_windows = []
    for mock in (False, True):
        current_topics = [classify_topic(item).topic_category for item in current if item.is_mock == mock]
        previous_topics = [classify_topic(item).topic_category for item in previous if item.is_mock == mock]
        for topic in sorted(set(current_topics + previous_topics)):
            n, p = current_topics.count(topic), previous_topics.count(topic)
            publication_windows.append(PublicationWindow(is_mock=mock, topic_category=topic,
                                                          current_count=n, previous_count=p, change=n-p))
    hotspots.sort(key=lambda row: (row.is_mock_involved,
        row.reviewed_score.information_value_score is None,
        -(row.reviewed_score.information_value_score or 0),
        -(row.reviewed_score.relevance_score or 0), row.hotspot_id))
    if use_llm_classification:
        logger.warning("LLM 主题补充显式启用，单次最多补充 20 条，其他记录使用规则")
    notices = [
        "资讯发布数量和来源数量不是玩家讨论量。",
        "没有真实、同口径的时间序列互动快照时，trend_score=null，热点仅为资讯线索，不构成玩家热度排名。",
        "模拟数据与真实数据分别计分和排序；模拟互动指标不用于真实热点结论。",
        "publication_* 仅描述已采集资讯发布量变化，不是完整媒体覆盖、玩家热度或观测连续性证明。",
    ]
    if options.data_scope == "all":
        notices.append("本报告包含模拟数据；每条热点保留 is_mock_involved，模拟结果仅供演示。")
    if not current:
        notices.append("所选时间窗口没有匹配的已采集记录。")
    if fused.truncated:
        notices.append(f"输入记录超过 {options.limit} 条上限，结果仅基于截断后返回的记录；发布变化计数不完整。")
    if use_llm_classification:
        notices.append("本次显式开启 LLM 语义补充，上限 20 条；不可用时保留规则，不将演示结果作为分类证据。")
    notices.append("本轮榜单使用 reviewed_score/evidence_v2；原顶层评分只为旧接口兼容保留，不能解读为当前完整评分。")
    report = HotspotReport(window=options.window, as_of=options.as_of, data_scope=options.data_scope,
                           hotspots=hotspots, input_count=len(current), previous_input_count=len(previous),
                           publication_change=len(current)-len(previous), truncated=fused.truncated,
                           issue_count=len(fused.issues),
                           issues=fused.issues, notices=notices, publication_windows=publication_windows)
    logger.info("Hotspot analysis window=%s scope=%s inputs=%s hotspots=%s trend_evidence=%s",
                options.window, options.data_scope, len(current), len(hotspots), report.heat_evidence_sufficient)
    return report


def analyze_hotspots(
    query: HotspotQuery | dict | None = None, *, engine: Engine | None = None,
    interaction_snapshots: list[InteractionSnapshot] | None = None,
    use_llm_classification: bool = False,
) -> HotspotReport:
    """Safe public entry point; rules by default, no writes or automatic paid requests."""
    try:
        if type(use_llm_classification) is not bool:
            raise TypeError("use_llm_classification must be an explicit boolean")
        return _analyze_hotspots(query, engine=engine, interaction_snapshots=interaction_snapshots,
                                 use_llm_classification=use_llm_classification)
    except Exception as error:
        logger.error("热点计算失败 type=%s", type(error).__name__)
        try:
            options = HotspotQuery.model_validate(query.model_dump() if isinstance(query, HotspotQuery)
                                                  else ({} if query is None else query))
        except Exception:
            options = HotspotQuery()
        return HotspotReport(window=options.window, as_of=options.as_of, data_scope=options.data_scope, issue_count=1,
            issues=[FusionIssue(code="fusion_error", message=f"热点评分失败，请检查配置和互动证据（{type(error).__name__}）。")])


def analyze_24h(*, game_name: str | None = None, data_scope: str = "real",
                as_of: datetime | None = None, limit: int = 500, **kwargs) -> HotspotReport:
    query = {"window": "24h", "game_name": game_name, "data_scope": data_scope, "limit": limit}
    if as_of is not None:
        query["as_of"] = as_of
    return analyze_hotspots(query, **kwargs)


def analyze_7d(*, game_name: str | None = None, data_scope: str = "real",
               as_of: datetime | None = None, limit: int = 500, **kwargs) -> HotspotReport:
    query = {"window": "7d", "game_name": game_name, "data_scope": data_scope, "limit": limit}
    if as_of is not None:
        query["as_of"] = as_of
    return analyze_hotspots(query, **kwargs)


def analyze_30d(*, game_name: str | None = None, data_scope: str = "real",
                as_of: datetime | None = None, limit: int = 500, **kwargs) -> HotspotReport:
    query = {"window": "30d", "game_name": game_name, "data_scope": data_scope, "limit": limit}
    if as_of is not None:
        query["as_of"] = as_of
    return analyze_hotspots(query, **kwargs)
