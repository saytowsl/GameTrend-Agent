"""Rule-first hotspot classification and transparent, evidence-bounded scoring."""

from datetime import datetime, timedelta
import logging
import re
from typing import Literal
import unicodedata
from urllib.parse import urlsplit

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, model_validator

from config import Settings, get_settings
from utils.normalizer import ContentItem

logger = logging.getLogger(__name__)

TOPICS = (
    "版本更新", "新游戏发布", "游戏活动", "角色或装备调整", "游戏平衡性",
    "玩家反馈", "游戏赛事", "游戏攻略", "游戏运营活动", "其他",
)

# Explicit keyword lists are a transparent baseline; extend with reviewed terms as needed.
TOPIC_KEYWORDS: dict[str, tuple[str, ...]] = {
    "版本更新": ("patch notes", "patch update", "version update", "update notes", "release notes", "update", "更新", "补丁", "版本", "更新日志", "新版本"),
    "新游戏发布": ("release date", "game launch", "now available", "early access", "launch trailer", "发售", "新游戏上线", "游戏发行", "抢先体验", "首发"),
    "游戏运营活动": ("season pass", "battle pass", "shop", "monetization", "purchase", "运营", "通行证", "商城", "充值", "付费", "礼包"),
    "角色或装备调整": ("character rework", "hero changes", "weapon changes", "item changes", "character", "hero", "weapon", "装备", "武器", "角色", "英雄", "技能调整"),
    "游戏平衡性": ("balance changes", "nerf", "buff", "balance update", "balanced", "balance", "平衡性", "削弱", "加强", "数值调整", "强度"),
    "游戏活动": ("limited-time event", "in-game event", "event rewards", "community event", "限时活动", "游戏活动", "活动奖励", "节日活动"),
    "游戏赛事": ("tournament", "championship", "esports", "major final", "赛事", "锦标赛", "总决赛", "电竞", "比赛结果"),
    "游戏攻略": ("guide", "walkthrough", "build guide", "strategy", "攻略", "指南", "教程", "配装", "打法"),
    "玩家反馈": ("player feedback", "community feedback", "players report", "players complain", "玩家反馈", "玩家建议", "社区意见", "玩家表示", "玩家希望", "匹配体验"),
}

LLM_CATEGORY_MAP = {
    "版本更新": "版本更新", "角色讨论": "角色或装备调整", "游戏活动": "游戏活动",
    "平衡性": "游戏平衡性", "游戏攻略": "游戏攻略", "匹配体验": "玩家反馈",
    "玩家建议": "玩家反馈", "游戏赛事": "游戏赛事", "其他": "其他",
}


class TopicClassification(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    topic_category: Literal[
        "版本更新", "新游戏发布", "游戏活动", "角色或装备调整", "游戏平衡性",
        "玩家反馈", "游戏赛事", "游戏攻略", "游戏运营活动", "其他",
    ]
    confidence: float = Field(ge=0, le=1)
    method: Literal["rules", "llm", "rules+llm"]
    matched_keywords: list[str] = Field(default_factory=list)
    evidence: str
    note: str = "分类基于提供的标题和正文，不证明新闻事实或玩家共识。"


class HotspotWeights(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    alpha: float = Field(ge=0, le=1, allow_inf_nan=False)
    beta: float = Field(ge=0, le=1, allow_inf_nan=False)
    gamma: float = Field(ge=0, le=1, allow_inf_nan=False)
    delta: float = Field(ge=0, le=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def sum_to_one(self):
        if abs(self.alpha + self.beta + self.gamma + self.delta - 1) > 1e-6:
            raise ValueError("评分权重之和必须为 1")
        return self

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "HotspotWeights":
        config = settings or get_settings()
        return cls(alpha=config.hotspot_weight_alpha, beta=config.hotspot_weight_beta,
                   gamma=config.hotspot_weight_gamma, delta=config.hotspot_weight_delta)


class ScoreEvidence(BaseModel):
    reliability: str
    trend: str
    consistency: str
    relevance: str
    missing_metrics: list[str] = Field(default_factory=list)
    weights: HotspotWeights
    aggregation: str = "总分 = αR + βT + γC + δG；缺失分项按 0 贡献且不重分配权重。"


class HotspotScore(BaseModel):
    reliability_score: float | None = Field(default=None, ge=0, le=100)
    trend_score: float | None = Field(default=None, ge=0, le=100)
    consistency_score: float | None = Field(default=None, ge=0, le=100)
    relevance_score: float = Field(ge=0, le=100)
    total_score: float = Field(ge=0, le=100)
    score_evidence: ScoreEvidence
    confidence: Literal["low", "medium", "high"]
    heat_evidence_sufficient: bool = False


class InteractionSnapshot(BaseModel):
    """Explicitly supplied observations, never synthesized from ContentItem counters.

    At least three timestamped snapshots for the same metric and source item are required. The caller must
    retain actual collection timestamps and evidence URLs. No collector currently produces these.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    source_name: str = Field(min_length=1)
    external_id: str = Field(min_length=1)
    observed_at: AwareDatetime
    source_url: HttpUrl | None
    is_mock: bool = Field(strict=True)
    like_count: int | None = Field(default=None, strict=True, ge=0)
    comment_count: int | None = Field(default=None, strict=True, ge=0)

    @model_validator(mode="after")
    def has_metric(self):
        if self.like_count is None and self.comment_count is None:
            raise ValueError("互动快照必须提供至少一个真实观测指标")
        if not self.is_mock and not self.source_url:
            raise ValueError("真实互动快照必须有输入来源链接")
        return self


def interaction_trend(items: list[ContentItem], snapshots: list[InteractionSnapshot], *,
                      now: datetime, window: timedelta, is_mock: bool) -> tuple[float | None, str]:
    """Compare observed interaction rates inside W; incomplete histories remain unknown."""
    valid_snapshots = [InteractionSnapshot.model_validate(row.model_dump() if isinstance(row, InteractionSnapshot) else row)
                       for row in snapshots]
    current_total = previous_total = observed_items = 0
    observations = []
    for item in items:
        candidates = [row for row in valid_snapshots
                      if row.source_name == item.source_name and row.external_id == item.external_id
                      and row.is_mock == is_mock == item.is_mock
                      and row.source_url == item.source_url
                      and max(item.published_at, now - window) <= row.observed_at <= now]
        candidates.sort(key=lambda row: row.observed_at)
        if len(candidates) < 3 or len({row.observed_at for row in candidates}) != len(candidates):
            continue
        common_metrics = [name for name in ("like_count", "comment_count")
                          if all(getattr(row, name) is not None for row in candidates)]
        if not common_metrics:
            continue
        if any(getattr(candidates[i + 1], name) < getattr(candidates[i], name)
               for name in common_metrics for i in range(len(candidates) - 1)):
            logger.warning("互动计数出现回退，拒绝计算趋势")
            continue
        midpoint = len(candidates) // 2
        counts = [sum(getattr(candidates[index], name) for name in common_metrics)
                  for index in (0, midpoint, len(candidates) - 1)]
        intervals = [(candidates[midpoint].observed_at - candidates[0].observed_at).total_seconds(),
                     (candidates[-1].observed_at - candidates[midpoint].observed_at).total_seconds()]
        if min(intervals) <= 0 or sum(intervals) < window.total_seconds() / 2:
            continue
        previous_total += (counts[1] - counts[0]) / intervals[0]
        current_total += (counts[2] - counts[1]) / intervals[1]
        observed_items += 1
        observations.append(f"{item.source_name}/{item.external_id}: 指标={','.join(common_metrics)}，"
                            f"累计数={counts}，间隔秒数={intervals}")
    label = "模拟互动演示" if is_mock else "有证据链接的真实互动观测"
    if observed_items != len(items) or not observed_items:
        return None, ("热度证据不足：需要每条关联记录在所选窗口内至少三个同口径真实互动快照，"
                      "覆盖至少半个窗口且观测不早于发布；不使用新闻条数或单次累计互动数推算。")
    if previous_total + current_total == 0:
        return None, f"{label}：前后观测段新增互动均为 0；没有足够变化证据。"
    score = 100 * current_total / (previous_total + current_total)
    return score, (f"{label}，完整覆盖 {observed_items} 条记录；前段互动速率={previous_total:.4f}/秒，"
                   f"后段互动速率={current_total:.4f}/秒；T=100×后段/(前段+后段)={score:.2f}。"
                   "50 表示新增互动速率持平；互动次数不是独立玩家人数。" + "；".join(observations))


def classify_topic(item: ContentItem | dict, *, use_llm: bool = False,
                   llm_result=None) -> TopicClassification:
    """Classify by input text. LLM is explicit opt-in and never blocks rule results."""
    rule = None
    try:
        content = ContentItem.model_validate(item.model_dump() if isinstance(item, ContentItem) else item)
        text = f"{content.title}\n{content.content}".casefold()
        def has_keyword(keyword: str, value: str) -> bool:
            if keyword.isascii():
                return bool(re.search(r"(?<!\w)" + re.escape(keyword) + r"(?!\w)", value))
            return keyword in value
        hits_by_category = {
            category: [keyword for keyword in keywords if has_keyword(keyword.casefold(), text)]
            for category, keywords in TOPIC_KEYWORDS.items()
        }
        scores = {category: sum(2 if has_keyword(keyword.casefold(), content.title.casefold()) else 1
                                for keyword in hits) for category, hits in hits_by_category.items()}
        ranked = sorted(((scores[category], category, hits) for category, hits in hits_by_category.items()), reverse=True)
        count, category, hits = ranked[0]
        second = ranked[1][0] if len(ranked) > 1 else 0
        confidence = 0.0 if count == 0 else min(0.95, 0.55 + 0.15 * min(count - 1, 2) + (0.15 if count > second else 0))
        rule = TopicClassification(topic_category=category if count else "其他", confidence=confidence,
            method="rules", matched_keywords=hits,
            evidence=("关键词命中：" + "、".join(hits) + f"；标题命中权重 2、正文命中权重 1，类别合计 {count}")
                     if hits else "没有命中配置关键词")
        if not use_llm or content.is_mock:
            return rule
        if llm_result is None:
            from analyzers.llm_analyzer import analyze_game_news
            llm_result = analyze_game_news(content)
        if (content.is_mock or not getattr(llm_result, "eligible_for_real_analysis", False)
                or getattr(llm_result, "analysis", None) is None):
            logger.warning("LLM 主题补充不可用；保留规则分类 status=%s", getattr(llm_result, "status", "invalid"))
            return rule
        if (llm_result.input_id != content.external_id
                or {str(url) for url in llm_result.input_evidence_urls} != {str(content.source_url)}
                or llm_result.analysis.game_name != content.game_name):
            logger.warning("LLM 分类证据与当前记录不匹配，保留规则结果")
            return rule
        from analyzers.llm_analyzer import validate_analysis_output
        checked = validate_analysis_output(llm_result.analysis.model_dump(), content)
        llm_category = LLM_CATEGORY_MAP.get(checked.topic_category, "其他")
        if count and llm_category != rule.topic_category:
            return rule.model_copy(update={
                "confidence": max(0.4, confidence - 0.15), "method": "rules+llm",
                "evidence": rule.evidence + f"；LLM 分类为 {llm_category}，与规则不一致，保留规则结果并降低置信度",
            })
        return rule.model_copy(update={
            "topic_category": llm_category,
            "confidence": max(rule.confidence, 0.75 if llm_category != "其他" else 0.4),
            "method": "rules+llm" if count else "llm",
            "evidence": rule.evidence + f"；LLM 语义补充分类为 {llm_category}",
        })
    except Exception as error:
        logger.error("热点主题分类失败 type=%s", type(error).__name__)
        if rule is not None:
            return rule
        return TopicClassification(topic_category="其他", confidence=0, method="rules",
                                   evidence=f"分类失败，保留为其他（{type(error).__name__}）")


def source_unit_count(items: list[ContentItem]) -> int:
    """Conservative coverage units, not proof that publishers are independent.

    Same source label, same hostname, or identical substantive body connects two records.
    Count connected components to avoid mirror/label inflation. Missing URL is one unknown unit.
    """
    parents = list(range(len(items)))

    def root(index):
        while parents[index] != index:
            index = parents[index]
        return index

    def body_key(item):
        return "".join(char for char in unicodedata.normalize("NFKC", item.content).casefold() if char.isalnum())

    hosts = []
    for item in items:
        host = (urlsplit(str(item.source_url)).hostname or "").removeprefix("www.") if item.source_url else ""
        labels = host.split(".")
        # Conservatively collapse last two labels; over-collapse of public suffixes is deliberate.
        hosts.append(".".join(labels[-2:]) if len(labels) > 2 else host)
    bodies = [body_key(item) for item in items]
    for i, left in enumerate(items):
        for j in range(i):
            same_host = hosts[i] == hosts[j]  # Includes two unverified/absent hostnames.
            exact_body = len(bodies[i]) >= 80 and bodies[i] == bodies[j]
            if left.source_name.casefold() == items[j].source_name.casefold() or same_host or exact_body:
                parents[root(i)] = root(j)
    return len({root(index) for index in range(len(items))})


def _score_hotspot(
    items: list[ContentItem], *, now: datetime, window: timedelta, is_mock: bool,
    weights: HotspotWeights | None = None,
    source_reliability: dict[str, int] | None = None,
    snapshots: list[InteractionSnapshot] | None = None,
    classification: TopicClassification | None = None,
    independent_source_count: int | None = None,
) -> HotspotScore:
    """Calculate indicators separately; news volume never acts as interaction heat."""
    if type(is_mock) is not bool or not items or any(item.is_mock != is_mock for item in items):
        logger.error("热点计分输入为空或真实/模拟标记不一致")
        raise ValueError("热点计分必须是非空且真实性一致的记录组")
    if now.tzinfo is None or now.utcoffset() is None or window <= timedelta(0):
        logger.error("热点计分时间窗口或时区无效")
        raise ValueError("计分必须使用带时区的时间和正时间窗口")
    active_weights = weights or HotspotWeights.from_settings()
    configured_reliability = get_settings().hotspot_source_reliability if source_reliability is None else source_reliability
    if any(type(value) is not int or not 0 <= value <= 100 for value in configured_reliability.values()):
        logger.error("来源可靠性评分配置无效")
        raise ValueError("来源可靠性必须为 0–100 整数")
    sources = sorted({item.source_name for item in items})
    rated = [(name, configured_reliability[name]) for name in sources if name in configured_reliability]
    reliability = sum(score for _, score in rated) / len(sources) if rated else None

    independent = source_unit_count(items)
    if independent_source_count is not None:
        if type(independent_source_count) is not int or independent_source_count < 1:
            logger.error("交叉来源计数参数无效")
            raise ValueError("交叉来源计数必须为正整数")
        independent = min(independent_source_count, independent)
    consistency = 100 * (independent - 1) / independent if independent >= 2 else 0.0

    # Explicit relevance rubric: known game (40), recognized non-Other topic (40),
    # and concrete game-specific source/content context (20). No article volume bonus.
    known_game = bool(items and items[0].game_name and items[0].game_name.strip())
    rule = classification or (classify_topic(items[0]) if items else None)
    recognized_topic = bool(rule and rule.topic_category != "其他" and rule.confidence >= 0.5)
    game_context = bool(items and (items[0].app_id or (items[0].game_name and items[0].game_name in items[0].title + items[0].content)))
    relevance = (40 if known_game else 0) + (40 if recognized_topic else 0) + (20 if game_context else 0)

    trend, trend_evidence = interaction_trend(items, snapshots or [], now=now, window=window, is_mock=is_mock)

    missing = [name for name, score in (("reliability", reliability), ("trend", trend), ("consistency", consistency))
               if score is None]
    if len(rated) < len(sources) and reliability is not None:
        missing.append("partial_source_reliability")
    score = (active_weights.alpha * (reliability or 0) + active_weights.beta * (trend or 0)
             + active_weights.gamma * (consistency or 0) + active_weights.delta * relevance)
    sufficient = not is_mock and trend is not None
    observed = sum(value is not None for value in (reliability, trend, consistency)) + 1
    confidence: Literal["low", "medium", "high"] = "low"
    if sufficient and observed >= 3 and reliability is not None:
        confidence = "medium"
    reliability_text = ("无来源可靠性配置；不赋予来源高分。" if reliability is None else
                        "已配置来源分：" + ", ".join(f"{name}={value}" for name, value in rated)
                        + f"；未配置来源按 0 贡献，除以全部 {len(sources)} 个来源={reliability:.1f}。")
    consistency_text = (f"{len(sources)} 个来源名称、{independent} 个保守来源单元，C=100×(n−1)/n={consistency:.1f}；"
                        "同来源名、同保守域名后缀或完整正文相同的转载合并计数；仅是候选覆盖，未独立核实事实或来源独立性。")
    relevance_text = f"已知游戏={known_game}，可识别主题={recognized_topic}，具体游戏上下文={game_context}；G={relevance}。"
    return HotspotScore(
        reliability_score=reliability, trend_score=trend, consistency_score=consistency,
        relevance_score=float(relevance), total_score=round(max(0, min(100, score)), 2),
        confidence=confidence, heat_evidence_sufficient=sufficient,
        score_evidence=ScoreEvidence(reliability=reliability_text, trend=trend_evidence,
            consistency=consistency_text, relevance=relevance_text, missing_metrics=missing,
            weights=active_weights),
    )


def score_hotspot(
    items: list[ContentItem], *, now: datetime, window: timedelta, is_mock: bool,
    weights: HotspotWeights | None = None,
    source_reliability: dict[str, int] | None = None,
    snapshots: list[InteractionSnapshot] | None = None,
    classification: TopicClassification | None = None,
    independent_source_count: int | None = None,
) -> HotspotScore:
    """Log computation failures without raw data; service callers return structured issues."""
    try:
        return _score_hotspot(items, now=now, window=window, is_mock=is_mock,
            weights=weights, source_reliability=source_reliability, snapshots=snapshots,
            classification=classification, independent_source_count=independent_source_count)
    except Exception as error:
        logger.error("热点指标计算失败 type=%s", type(error).__name__)
        raise


def score_evidence_summary(score: HotspotScore) -> dict[str, object]:
    """Human-readable calculation evidence for reports and CLI consumers."""
    return {
        "weights": score.score_evidence.weights.model_dump(),
        "scores": {"R": score.reliability_score, "T": score.trend_score,
                   "C": score.consistency_score, "G": score.relevance_score,
                   "S": score.total_score},
        "formula": "S=alpha*R+beta*T+gamma*C+delta*G; missing components contribute zero without reweighting",
        "details": score.score_evidence.model_dump(exclude={"weights"}),
        "heat_evidence_sufficient": score.heat_evidence_sufficient,
        "confidence": score.confidence,
    }


class ReviewedHotspotScore(BaseModel):
    """v2 ranking contract. Legacy HotspotScore remains available for existing callers."""

    version: Literal["evidence_v2"] = "evidence_v2"
    reliability_score: float | None = Field(default=None, ge=0, le=100)
    trend_score: float | None = Field(default=None, ge=0, le=100)
    consistency_score: float | None = Field(default=None, ge=0, le=100)
    relevance_score: float | None = Field(default=None, ge=0, le=100)
    composite_score: float | None = Field(default=None, ge=0, le=100)
    information_value_score: float | None = Field(default=None, ge=0, le=100)
    player_heat_score: float | None = Field(default=None, ge=0, le=100)
    information_evidence_coverage: float = Field(ge=0, le=1)
    missing_metrics: list[str]
    evidence: dict[str, str]
    weights: HotspotWeights
    heat_notice: str = "暂无真实热度数据"
    score_notice: str


def assess_hotspot_evidence(
    items: list[ContentItem], *, legacy: HotspotScore, source_reliability: dict[str, int] | None = None,
) -> ReviewedHotspotScore:
    """No zero-fill totals. Information ranking requires an observed source/consistency metric.

    Full S is only returned when all positive-weight dimensions exist. Information score excludes
    T, and requires all positive-weight R/C/G values; partial scores never rank as full scores.
    """
    from analyzers.event_aggregator import content_terms, normalized

    if not items or len({(item.game_name, item.is_mock) for item in items}) != 1:
        logger.error("Reviewed score requires one game and provenance group")
        raise ValueError("评分输入必须为同一游戏与真实性的非空组")
    ratings = get_settings().hotspot_source_reliability if source_reliability is None else source_reliability
    if any(type(value) is not int or not 0 <= value <= 100 for value in ratings.values()):
        logger.error("Reviewed score source configuration invalid")
        raise ValueError("来源评级必须为 0–100 整数")
    sources = sorted({item.source_name for item in items})
    R = sum(ratings[name] for name in sources)/len(sources) if all(name in ratings for name in sources) else None
    R_reason = ("全部来源有明确配置评级，按来源名称去重平均；评级是政策先验，不是事实概率。"
                if R is not None else "证据不足：至少一个来源没有明确评级，不自动给 Steam 或聚合转载高分。")
    independent = source_unit_count(items)
    C = None
    C_reason = "证据不足：不足两个独立候选来源单元；单一来源或完全转载不等于观点不一致。"
    if independent >= 2:
        pairs = []
        for index, left in enumerate(items):
            for right in items[index+1:]:
                if source_unit_count([left, right]) < 2:
                    continue
                a, b = content_terms(left.content), content_terms(right.content)
                if len(a) >= 5 and len(b) >= 5:
                    pairs.append(len(a & b)/min(len(a), len(b)))
        if pairs:
            C = 100 * sum(pairs)/len(pairs)
            C_reason = (f"{len(pairs)} 对不同候选来源正文主题词重合率的均值×100={C:.2f}；"
                        "同名来源、保守域名后缀、完整转载归为一单元。这是内容一致性代理，不是事实核验。")
        else:
            C_reason = "证据不足：有不同来源但缺少至少五个正文主题词的可比文本。"
    contributions = []
    for item in items:
        topic = classify_topic(item)
        known = 25 if item.game_name else 0
        game_in_text = 15 if item.game_name and normalized(item.game_name) in normalized(item.title+" "+item.content) else 0
        topical = 35 * topic.confidence if topic.topic_category != "其他" else 0
        impacts = ("matchmaking", "balance", "weapon", "hero", "guide", "tournament", "event", "patch",
                   "更新", "匹配", "平衡", "攻略", "角色", "赛事", "活动", "反馈", "需求")
        impact_hits = sum(bool(re.search(r"\b"+re.escape(term)+r"\b", normalized(item.title+" "+item.content)))
                          if term.isascii() else term in normalized(item.title+" "+item.content) for term in impacts)
        actionable = 25 * min(impact_hits, 3)/3
        contributions.append((known, game_in_text, topical, actionable))
    G = sum(sum(row) for row in contributions)/len(contributions)
    G_reason = ("逐条计算后等权平均：已知游戏25 + 原文明确提及游戏15 + 非其他主题的规则置信值×35 "
                "+ 玩家相关操作主题词种类min(k,3)/3×25；不因新闻数或AppID加满分。"
                f"本组各项均值={[round(sum(row[i] for row in contributions)/len(contributions), 2) for i in range(4)]}。"
                "该规则未校准，不是玩家需求测量；聚合条数不增加分值。")
    T = legacy.trend_score
    weights = legacy.score_evidence.weights
    values = {"R": R, "T": T, "C": C, "G": G}
    w = dict(zip(values, (weights.alpha, weights.beta, weights.gamma, weights.delta), strict=True))
    full = all(values[name] is not None or w[name] == 0 for name in values)
    S = sum(w[name]*values[name] for name in values if w[name] and values[name] is not None) if full else None
    information_weight = weights.alpha + weights.gamma + weights.delta
    coverage = (sum(w[name] for name in ("R", "C", "G") if values[name] is not None)/information_weight
                if information_weight else 0)
    information = None
    if information_weight and all(values[name] is not None or w[name] == 0 for name in ("R", "C", "G")):
        information = sum(w[name]*values[name] for name in ("R", "C", "G") if w[name])/information_weight
    heat = T if not items[0].is_mock and legacy.heat_evidence_sufficient else None
    return ReviewedHotspotScore(reliability_score=R, trend_score=T, consistency_score=C,
        relevance_score=round(G, 2), composite_score=round(S, 2) if S is not None else None,
        information_value_score=round(information, 2) if information is not None else None,
        player_heat_score=heat, information_evidence_coverage=round(coverage, 4),
        missing_metrics=[name for name, value in values.items() if value is None],
        evidence={"R": R_reason, "T": legacy.score_evidence.trend, "C": C_reason, "G": G_reason,
                  "S": "S=αR+βT+γC+δG；正权重维度有缺失则为空，不填零、不重分配权重。",
                  "information": "信息价值=(αR+γC+δG)/(α+γ+δ)，仅全部正权重信息维度可用时计算。"},
        weights=weights, heat_notice="真实互动变化指标，不等于独立玩家人数或全社区热度" if heat is not None else "暂无真实热度数据",
        score_notice="评分证据完整" if information is not None else "信息价值评分证据不足；只展示已知维度，不生成伪完整分数。")
