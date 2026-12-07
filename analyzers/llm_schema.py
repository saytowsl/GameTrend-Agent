"""Strict phase-three output contract, grounded in the text actually sent to the model."""

import json
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, PrivateAttr, StringConstraints, ValidationInfo, model_validator


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]
Possible = Annotated[str, StringConstraints(strip_whitespace=True, min_length=4, max_length=700, pattern=r"^可能[：:]")]
Hypothesis = Annotated[str, StringConstraints(strip_whitespace=True, min_length=4, max_length=700, pattern=r"^假设[：:]")]
Idea = Annotated[str, StringConstraints(strip_whitespace=True, min_length=4, max_length=700, pattern=r"^建议[：:]")]
MAX_STRUCTURED_OUTPUT_CHARS = 30000


class StructuredNewsAnalysis(BaseModel):
    """All nine fields are required; empty lists disclose absent evidence, not omissions."""
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    _evidence_context: dict[str, Any] | None = PrivateAttr(default=None)

    summary: Text = Field(description="以‘输入新闻提到：’开头；仅摘要提供的文本，不能声称独立核实")
    topic_category: Literal["版本更新", "新游戏发布", "游戏活动", "角色或装备调整", "游戏平衡性",
                            "玩家反馈", "游戏赛事", "游戏攻略", "游戏运营活动", "其他"]
    key_findings: list[Text] = Field(min_length=1, max_length=8, description="归因于输入的主要发现，不扩展输入事实")
    player_concerns: list[Possible] = Field(max_length=8, description="仅为可能的关注点，不是实测玩家共识；无依据时为空")
    evidence_urls: list[HttpUrl] = Field(max_length=1)
    facts: list[Text] = Field(max_length=10, description="逐字引用实际提交的标题/正文片段，保留原文语言；仅表示原文说法，不证明真实性")
    hypotheses: list[Hypothesis] = Field(max_length=8, description="待进一步验证的假设；不得当作事实")
    uncertainty: str = Field(min_length=8, max_length=1200, pattern=r"^不确定性[：:]")
    growth_ideas: list[Idea] = Field(max_length=6, description="未验证的增长建议；没有依据时为空，不提供虚构增长率")

    @model_validator(mode="after")
    def check_evidence(self, info: ValidationInfo):
        context = info.context or self._evidence_context
        if context is None:
            raise ValueError("结构化分析必须使用实际输入上下文校验")
        allowed = set(context["allowed_urls"])
        urls = [str(url) for url in self.evidence_urls]
        if set(urls) != allowed or len(urls) != len(set(urls)):
            raise ValueError("证据 URL 必须精确来自实际输入，不得遗漏、新增或重复")
        if not self.summary.startswith("输入新闻提到："):
            raise ValueError("摘要必须明确归因于输入新闻")
        submitted = " ".join(context["submitted_text"].split())
        if any(" ".join(fact.split()) not in submitted for fact in self.facts):
            raise ValueError("facts 必须逐字取自实际提交的标题或正文，不能使用截断之外的内容")
        for group in (self.key_findings, self.facts, self.player_concerns, self.hypotheses, self.growth_ideas):
            if len(group) != len(set(group)):
                raise ValueError("同类分析条目不能重复")
        texts = [self.summary, self.uncertainty, *self.key_findings, *self.facts,
                 *self.player_concerns, *self.hypotheses, *self.growth_ideas]
        for text in texts:
            for candidate in re.findall(r"https?://[^\s<>\"'）)\]，。；]+", text, flags=re.I):
                if str(HttpUrl(candidate.rstrip(".,;!"))) not in allowed:
                    raise ValueError("分析正文不能包含输入以外的 URL")
        for text in [*self.player_concerns, *self.hypotheses, *self.growth_ideas]:
            if re.search(r"\d+(?:\.\d+)?\s*[%％]|保证增长|必然增长|已实现增长|guaranteed growth", text, re.I):
                raise ValueError("假设和建议不能编造定量增长或确定成效")
        self._evidence_context = {"allowed_urls": tuple(allowed), "submitted_text": context["submitted_text"]}
        return self


def parse_json_object(raw: str) -> dict:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("模型响应为空")
    if len(raw) > MAX_STRUCTURED_OUTPUT_CHARS:
        raise ValueError("模型响应过长")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("模型 JSON 包含重复字段")
            result[key] = value
        return result
    def reject_constant(_):
        raise ValueError("JSON 常量无效")
    data = json.loads(raw, object_pairs_hook=unique, parse_constant=reject_constant)
    if not isinstance(data, dict):
        raise ValueError("模型必须返回 JSON 对象")
    return data


def validate_structured_news(output: str | dict, *, title: str, content: str, evidence_urls: list[str]) -> StructuredNewsAnalysis:
    data = parse_json_object(output) if isinstance(output, str) else output
    return StructuredNewsAnalysis.model_validate(data, context={
        "allowed_urls": tuple(str(HttpUrl(url)) for url in evidence_urls),
        "submitted_text": title + "\n" + content,
    })
