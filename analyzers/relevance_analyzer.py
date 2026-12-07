"""Explainable contextual relevance; metadata or one keyword alone cannot prove relevance."""

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from utils.normalizer import _clean_text


CATEGORIES = (
    "游戏版本更新", "游戏活动", "游戏赛事", "游戏角色或装备", "游戏平衡性",
    "玩家体验", "游戏社区运营", "游戏行业动态", "低相关性或无关资讯",
)
ALIASES = {
    "CS2": ("cs2", "counter-strike", "counter strike", "反恐精英"),
    "Dota 2": ("dota 2", "dota2", "dota", "刀塔"),
    "PUBG": ("pubg", "battlegrounds", "绝地求生"),
    "Apex Legends": ("apex legends", "apexlegends", "apex", "апекс"),
    "Stardew Valley": ("stardew valley", "星露谷"),
}
PATTERNS = {
    "游戏版本更新": r"\b(?:patch(?:es)?|update|release notes|fixed|исправ\w*|обновлен\w*|патч\w*)\b|版本|补丁|更新|修复",
    "游戏活动": r"\b(?:event|ltm|rewards|festival|событи\w*|награ\w*)\b|游戏活动|限时活动|活动奖励|节日",
    "游戏赛事": r"\b(?:tournament|championship|esports|major|pgc|турнир\w*|кибер\w*|мейджор\w*)\b|赛事|锦标赛|电竞|总决赛",
    "游戏角色或装备": r"\b(?:hero|character|weapon|equipment|items?|геро\w*|оруж\w*|предмет\w*)\b|角色|英雄|武器|装备",
    "游戏平衡性": r"\b(?:balance|nerf|buff|баланс\w*)\b|平衡|削弱|加强|数值调整",
    "玩家体验": r"\b(?:matchmaking|anti-cheat|latency|crash|feedback|queue|experience|подбор\w*|игрок\w*)\b|玩家|匹配|排队|卡顿|体验|外挂|攻略|指南",
    "游戏社区运营": r"\b(?:community|giveaway|battle pass|custom games|сообществ\w*)\b|社区|通行证|运营|福利",
    "游戏行业动态": r"\b(?:industry|developer|interview|merchandise|creator|разработчик\w*)\b|游戏行业|开发商|采访|周边商品",
}
IMPACTS = (
    r"\b(?:gameplay|mechanics|mode|matches|matching|matchmaking|players|map[s]?|ranked|игров\w*|механик\w*|режим\w*|карт\w*)\b|玩法|机制|地图|匹配|游戏体验",
    r"\b(?:fixed|adjust|changes|balance|hero|weapon|crash|исправ\w*|изменени\w*|оруж\w*|баланс\w*)\b|修复|调整|平衡|角色|装备|更新",
    r"\b(?:teams|championship|tournament|rewards|event|schedule|турнир\w*|команд\w*|событи\w*)\b|赛程|赛事|队伍|活动|奖励",
)


class NewsRelevance(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    category: Literal["游戏版本更新", "游戏活动", "游戏赛事", "游戏角色或装备", "游戏平衡性",
                      "玩家体验", "游戏社区运营", "游戏行业动态", "低相关性或无关资讯"]
    score: float | None = Field(default=None, ge=0, le=100)
    confidence: float = Field(ge=0, le=1)
    status: Literal["relevant", "review", "low"]
    reasons: list[str]
    evidence_spans: list[str] = Field(default_factory=list)
    notice: str = "规则置信度未经人工标注集校准；相关性不证明事实或玩家需求。"

    @property
    def core_eligible(self) -> bool:
        return self.status != "low"


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _mentions(text: str, game: str | None) -> bool:
    if not game:
        return False
    return any(re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", text)
               if alias.isascii() else alias in text for alias in ALIASES.get(game, (_norm(game),)))


def assess_news_relevance(item) -> NewsRelevance:
    """Combine game identity, sentence context, action/object support and competing intent.

    Input can be a ContentItem or a RelatedNews; neither original text nor URL is changed.
    Unsupported languages/short excerpts are review cases, never automatic rejection.
    """
    title, body = _clean_text(item.title, single_line=True), _clean_text(item.content)
    t, b = _norm(title), _norm(body)
    text = t + "\n" + b
    target = _mentions(text, item.game_name)
    spans = [s.strip() for s in re.split(r"[\n。!?！？]|(?<=[a-zа-я])\.\s+", text) if s.strip()]
    title_categories = [cat for cat, pattern in PATTERNS.items() if re.search(pattern, t)]
    supported = []
    for span in spans:
        impact_count = sum(bool(re.search(pattern, span)) for pattern in IMPACTS)
        if impact_count >= 2:
            supported.append(span)
    # The article's main purpose takes precedence over incidental patch words in its footer.
    physical_trade = re.search(
        r"merchandise|real knife|physical (?:goods|knife)|настоящ\w*\s+нож|现实商品|实物交易|周边商品", t)
    unrelated = re.search(r"real estate|car crash|election results|недвижим\w*|交通事故|楼市|无关社会新闻|房产交易", t)
    other_game = any(_mentions(t, game) for game in ALIASES if game != item.game_name)
    if physical_trade or (unrelated and not supported) or (other_game and not _mentions(t, item.game_name)):
        return NewsRelevance(category="游戏行业动态" if physical_trade and target else "低相关性或无关资讯",
            score=25 if physical_trade and target else 10, confidence=0.9, status="low",
            reasons=["主旨为现实商品/周边交易、非游戏事件或另一游戏；游戏名称及附带更新词不足以支持核心热点。",
                     "仅从核心榜与创意输入排除，原始资讯及 URL 保留。"], evidence_spans=[title[:300]])
    title_body_support = bool(title_categories and body.strip() and
                              any(re.search(pattern, b) for pattern in IMPACTS))
    relevant = bool(item.game_name and (target or len(supported) > 0) and
                    (supported or (target and title_body_support)))
    # Community observations are discussion records, not article metadata or news heat.
    if item.source_type == "community" and item.game_name and re.search(
            r"希望|建议|匹配|体验|排队|游戏|\b(?:i think|i want|feedback|matchmaking)\b", text):
        relevant = True
        title_body_support = True
    if relevant:
        category = (title_categories or [cat for cat, pattern in PATTERNS.items() if re.search(pattern, text)]
                    or ["玩家体验"])[0]
        if category == "游戏行业动态" and not supported:
            return NewsRelevance(category=category, score=45, confidence=0.55, status="review",
                reasons=["与游戏有关但缺少直接玩法/社区影响上下文，待人工确认。"], evidence_spans=[title[:300]])
        score = 55 + 15*int(target) + 10*int(bool(title_categories)) + 10*int(bool(supported))
        return NewsRelevance(category=category, score=score, confidence=0.85 if target and supported else 0.65,
            status="relevant", reasons=["游戏身份与原文行动/对象上下文相互支持，而非单个关键词命中。",
                "原文未明确提及游戏时，仅使用元数据与多个游戏机制上下文支持，仍需核对适用范围。" if not target else "原文明确提及目标游戏。"],
            evidence_spans=([title[:300]] + [s[:300] for s in supported[:2]]))
    return NewsRelevance(category="游戏行业动态" if "游戏行业动态" in title_categories else "低相关性或无关资讯",
        score=None, confidence=0.3, status="review",
        reasons=["待人工确认：标题/正文不足，或缺少游戏身份与动作/对象的共同上下文；不能仅凭采集 AppID 或关键词判定。"],
        evidence_spans=[title[:300]])
