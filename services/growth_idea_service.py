"""Read-only content selection and optional generation with append-only model-call audits."""

from datetime import UTC, datetime
import logging
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy.engine import Engine

from agents.growth_idea_agent import GrowthIdeaResult, generate_growth_ideas
from analyzers.player_insight_analyzer import PlayerInsightResult
from services.data_fusion_service import query_fused_data
from services.hotspot_service import WINDOWS, analyze_hotspots
from services.player_insight_service import analyze_stored_player_insights
from services.llm_audit_service import save_llm_call
from utils.llm_client import LLMCallState

logger = logging.getLogger(__name__)


class GrowthIdeaQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    game_name: str = Field(min_length=1, max_length=255)
    window: Literal["24h", "7d", "30d"] = "7d"
    data_scope: Literal["real", "mock"] = "real"
    as_of: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    idea_count: int = Field(default=6, ge=5, le=12, strict=True)
    min_score: float = Field(default=0, ge=0, le=100, strict=True, allow_inf_nan=False)
    max_hotspots: int = Field(default=5, ge=1, le=5, strict=True)


class GrowthIdeaReport(BaseModel):
    status: Literal["success", "exploratory", "insufficient_data", "skipped", "error"]
    game_name: str | None = None
    is_mock: bool | None = None
    result: GrowthIdeaResult | None = None
    hotspot_count: int = 0
    hotspot_input_truncated: bool = False
    community_comment_count: int | None = None
    player_insight_status: str = "not_provided"
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    audit_ids: list[int] = Field(default_factory=list)
    audit_saved: bool | None = None


def generate_game_growth_ideas(
    query: GrowthIdeaQuery | dict, *, player_insight: PlayerInsightResult | None = None,
    use_llm: bool = False, allow_mock: bool = False, engine: Engine | None = None,
) -> GrowthIdeaReport:
    """Rules by default; opt-in LLM also permits generating missing player insight first.

    This plans experiments only. It never publishes posts, messages players, allocates rewards,
    modifies comments/news, or interprets article counts as player demand.
    """
    try:
        if type(use_llm) is not bool or type(allow_mock) is not bool:
            raise ValueError("Mode flags must be explicit booleans")
        options = GrowthIdeaQuery.model_validate(query.model_dump() if isinstance(query, GrowthIdeaQuery) else query)
    except Exception as error:
        logger.warning("Growth service invalid query type=%s", type(error).__name__)
        return GrowthIdeaReport(status="error", errors=["增长创意查询无效，请检查游戏、时间窗口、筛选阈值和显式模式开关。"])
    mock = options.data_scope == "mock"
    if mock and not allow_mock:
        return GrowthIdeaReport(status="skipped", game_name=options.game_name, is_mock=True,
                                warnings=["模拟来源需显式 allow_mock=True；结果仍为模拟数据探索性建议。"])
    try:
        hotspots = analyze_hotspots({"game_name": options.game_name, "window": options.window,
            "data_scope": options.data_scope, "as_of": options.as_of, "limit": 2000}, engine=engine)
        if hotspots.status != "success":
            return GrowthIdeaReport(status="error", game_name=options.game_name, is_mock=mock,
                errors=["热点查询存在错误，未基于不完整的错误结果生成创意。"],
                warnings=[issue.message for issue in hotspots.issues])
        warnings = list(hotspots.notices)
        audit_ids = []
        audit_failed = False
        if hotspots.truncated:
            warnings.append("热点输入已截断，筛选仅覆盖返回记录。")
        insight_status = "provided" if player_insight is not None else "not_provided"
        comment_count = None
        if player_insight is None:
            comments = query_fused_data({"game_name": options.game_name, "data_scope": options.data_scope,
                "source_type": "community", "published_from": options.as_of - WINDOWS[options.window],
                "published_to": options.as_of, "limit": 2000}, engine=engine)
            if comments.status != "success":
                return GrowthIdeaReport(status="error", game_name=options.game_name, is_mock=mock,
                                         errors=["社区证据查询失败，不能判断玩家需求是否可用。"])
            usable = [row for row in comments.items if row.collected_at <= options.as_of]
            comment_count = len(usable)
            if comments.truncated:
                warnings.append("社区评论计数基于截断后的可见记录，并非完整样本。")
            if not usable:
                insight_status = "insufficient_data"
                warnings.append("数据不足：没有符合范围的真实社区评论。" if not mock else "数据不足：没有符合范围的模拟社区评论。")
            elif use_llm:
                insight_started = datetime.now(UTC)
                insight_report = analyze_stored_player_insights({"game_name": options.game_name,
                    "data_scope": options.data_scope, "published_from": options.as_of - WINDOWS[options.window],
                    "published_to": options.as_of, "collected_to": options.as_of, "max_comments": 20},
                    engine=engine, allow_mock=allow_mock)
                if insight_report.result is not None:
                    insight_result = insight_report.result
                    attempted = insight_result.mode == "llm"
                    state = LLMCallState(status="success" if insight_report.status in {"success", "mock_analysis"}
                        else "failed" if attempted else "blocked", attempted=attempted, started_at=insight_started,
                        error_code=insight_result.error_code,
                        evidence_urls=[str(row.original.source_url) for row in insight_result.input_comments
                                       if attempted and row.original.source_url])
                    audit_id = save_llm_call(state, game=options.game_name, is_mock=mock, task="player_insight", engine=engine)
                    if audit_id is None:
                        audit_failed = True
                    else:
                        audit_ids.append(audit_id)
                insight_status = insight_report.status
                if insight_report.status in {"success", "mock_analysis"}:
                    player_insight = insight_report.result
                else:
                    warnings.append("玩家洞察未生成可接受结果，创意仅使用热点资讯，不编造需求：" + insight_report.status)
                    if insight_report.result and insight_report.result.error_code:
                        warnings.append("玩家洞察调用失败：" + insight_report.result.error_code)
            else:
                insight_status = "not_analyzed"
                warnings.append("存在社区评论但规则模式未调用 LLM；未把原始评论自动包装成已校验需求。")
        if player_insight is not None and any(row.original.collected_at > options.as_of or row.original.published_at > options.as_of
                                               for row in player_insight.input_comments):
            return GrowthIdeaReport(status="error", game_name=options.game_name, is_mock=mock,
                                     errors=["玩家洞察包含评估时点之后的评论，不用于历史回看生成。"])
        if player_insight is not None and (player_insight.game_name != options.game_name or player_insight.is_mock != mock):
            return GrowthIdeaReport(status="error", game_name=options.game_name, is_mock=mock,
                                     errors=["玩家洞察与查询游戏或真实/模拟范围不一致。"])
        result = generate_growth_ideas(hotspots.hotspots, player_insight, idea_count=options.idea_count,
            min_score=options.min_score, max_hotspots=options.max_hotspots, use_llm=use_llm, allow_mock=allow_mock)
        if result.llm_call is not None:
            audit_id = save_llm_call(result.llm_call, game=options.game_name, is_mock=mock, engine=engine)
            if audit_id is None:
                audit_failed = True
            else:
                audit_ids.append(audit_id)
        if audit_failed:
            warnings.append("模型调用状态未成功保存到 SQLite，请检查数据库；本次状态仍显示在结果中。")
        logger.info("Growth service status=%s ideas=%s is_mock=%s", result.status, len(result.ideas), mock)
        return GrowthIdeaReport(status=result.status, game_name=options.game_name, is_mock=mock,
            result=result, hotspot_count=len(hotspots.hotspots), hotspot_input_truncated=hotspots.truncated,
            community_comment_count=comment_count, player_insight_status=insight_status,
            warnings=warnings + result.warnings, errors=result.errors, audit_ids=audit_ids,
            audit_saved=(not audit_failed if result.llm_call is not None or audit_ids or audit_failed else None))
    except Exception as error:
        logger.warning("Growth service failed type=%s", type(error).__name__)
        return GrowthIdeaReport(status="error", game_name=options.game_name, is_mock=mock,
                                errors=["增长创意流程执行失败，未返回未经校验的结果。"])
