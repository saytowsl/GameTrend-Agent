"""Contracts for a single intelligence agent; every substantive claim has citations."""

from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, model_validator

Game = Literal["CS2", "Dota 2", "PUBG", "Apex Legends", "Stardew Valley"]
Window = Literal["24h", "7d", "30d"]
Goal = Literal["游戏资讯查询", "游戏热点分析", "趋势分析", "证据核验", "版本更新分析", "玩家关注点分析", "游戏活动分析", "增长创意生成", "综合情报报告"]
Intent = Literal["news_query", "hotspots", "trends", "evidence_verification", "player_insights", "version_update", "game_event", "growth", "comprehensive"]
WINDOWS = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TaskPlan(Contract):
    user_task: str = Field(min_length=1, max_length=2000)
    game_name: Game
    window: Window = "7d"
    as_of: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    goals: list[Goal] = Field(min_length=1, max_length=9)
    intent: Intent = "news_query"
    topic_category: str | None = None
    suggestion_count: int = Field(default=3, ge=1, le=6)
    idea_type: Literal["内容运营", "活动运营", "用户增长", "全部"] = "全部"
    planned_tools: list[str]
    forbidden_tools: list[str] = Field(default_factory=list)
    optional_tools: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


class ToolQuery(Contract):
    game_name: Game
    window: Window = "7d"
    limit: int = Field(default=12, ge=1, le=30, strict=True)
    keyword: str | None = Field(default=None, min_length=1, max_length=100)
    topic_category: str | None = Field(default=None, max_length=50)


class Evidence(Contract):
    evidence_id: str = Field(pattern=r"^ev_[a-f0-9]{20}$")
    evidence_url: HttpUrl
    game_name: Game
    source_name: str
    source_type: Literal["news", "community"]
    title: str
    excerpt: str = Field(max_length=900)
    published_at: AwareDatetime
    collected_at: AwareDatetime
    is_mock: Literal[False] = False
    record_ref: str | None = None


class Citation(Contract):
    evidence_id: str = Field(pattern=r"^ev_[a-f0-9]{20}$")
    evidence_url: HttpUrl


class ReportClaim(Contract):
    kind: Literal["source_fact", "model_inference", "operational_hypothesis"]
    text: str = Field(min_length=1, max_length=1200)
    citations: list[Citation] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def distinguish_claims(self):
        if self.kind == "model_inference" and not self.text.startswith("推断："):
            raise ValueError("模型推断必须以推断：开头")
        if self.kind == "operational_hypothesis" and not self.text.startswith("假设："):
            raise ValueError("运营假设必须以假设：开头")
        return self


class StatisticClaim(Contract):
    """Query-level statistics never borrow an individual article URL."""
    query_id: str = Field(pattern=r"^query_[a-f0-9]{20}$")
    metric: Literal["publication_count", "sample_count"]
    value: int = Field(ge=0, strict=True)


class IntelligenceReport(Contract):
    title: str = Field(min_length=1, max_length=200)
    claims: list[ReportClaim] = Field(max_length=24)
    limitations: list[str] = Field(min_length=1, max_length=16)
    statistics: list[StatisticClaim] = Field(default_factory=list, max_length=8)
    execution_metadata: dict = Field(default_factory=dict)


class VerifyArguments(Contract):
    claims: list[ReportClaim] = Field(max_length=24)
    statistics: list[StatisticClaim] = Field(default_factory=list, max_length=8)


class ToolError(Contract):
    code: str
    message: str


class ToolResult(Contract):
    tool_name: str
    status: Literal["success", "insufficient_data", "error"]
    data: dict = Field(default_factory=dict)
    evidence: list[Evidence] = Field(default_factory=list)
    errors: list[ToolError] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)
    provenance: dict = Field(default_factory=dict)


class SearchResult(Contract):
    items: list[dict]
    matched_count: int = Field(ge=0)
    truncated: bool


class HotspotsResult(Contract):
    hotspots: list[dict]
    input_count: int = Field(ge=0)
    excluded_count: int = Field(ge=0)


class TrendsResult(Contract):
    series: list[dict]
    publication_count: int = Field(ge=0)
    evidence_sample_count: int = Field(ge=0)
    truncated: bool
    metric: Literal["资讯发布数量"] = "资讯发布数量"


class InsightsResult(Contract):
    comments: list[dict]
    sample_count: int = Field(ge=0)
    analysis_level: Literal["raw_feedback_evidence"] = "raw_feedback_evidence"


class VerificationResult(Contract):
    valid: bool
    checked_claims: int
    checked_statistics: int = 0
    issues: list[str]
    meaning: str = "验证输入溯源与原文引句，不证明事实真实或推断/运营效果正确。"


class AgentDecision(Contract):
    action: Literal["tool", "finish"]
    reason: str = Field(min_length=1, max_length=500)
    tool_name: str | None = None
    arguments: dict = Field(default_factory=dict)
    report: IntelligenceReport | None = None

    @model_validator(mode="after")
    def valid_action(self):
        if self.action == "tool" and (not self.tool_name or self.report is not None):
            raise ValueError("工具决策必须指定工具，不能同时提交报告")
        if self.action == "finish" and (self.report is None or self.tool_name is not None):
            raise ValueError("完成决策必须提交报告")
        return self


class ToolCallRecord(Contract):
    index: int
    tool_name: str
    arguments: dict
    reason: str
    started_at: AwareDatetime
    finished_at: AwareDatetime
    result: ToolResult
    execution_mode: Literal["sqlite", "mock_tool"] = "sqlite"


class AgentResult(Contract):
    status: Literal["success", "partial", "insufficient_data", "needs_input", "error", "limit_reached"]
    # Legacy API capability flag, retained for existing callers. Actual execution
    # identity is run_mode + stage metadata, never inferred from report wording.
    mode: Literal["llm", "rules"]
    run_mode: Literal["real_llm", "mock", "rule"] = "rule"
    execution_metadata: dict = Field(default_factory=dict)
    user_task: str
    plan: TaskPlan | None = None
    calls: list[ToolCallRecord] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    report: IntelligenceReport | None = None
    llm_calls: list[dict] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)
    max_tool_calls: int = Field(default=8, ge=2, le=12)
