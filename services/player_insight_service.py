"""Query stored community comments and preserve a one-to-one input/result audit trail."""

from datetime import UTC, datetime
import logging
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Integer, cast, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from analyzers.player_insight_analyzer import PlayerInsightResult, analyze_player_comments
from config import get_settings
from database.db import get_engine
from database.models import ContentRecord

logger = logging.getLogger(__name__)
MAX_QUERY_COMMENTS = 500


class PlayerInsightQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    game_name: str = Field(min_length=1, max_length=255)
    data_scope: Literal["real", "mock"] = "real"
    published_from: AwareDatetime | None = None
    published_to: AwareDatetime | None = None
    collected_to: AwareDatetime | None = None
    max_comments: int = Field(default=20, ge=1, le=30, strict=True)

    @model_validator(mode="after")
    def check_range(self):
        if self.published_from and self.published_to and self.published_from > self.published_to:
            raise ValueError("开始时间不得晚于结束时间")
        return self


class PlayerInsightReport(BaseModel):
    status: Literal["success", "mock_analysis", "insufficient_data", "unavailable", "error"]
    game_name: str
    is_mock: bool
    result: PlayerInsightResult | None = None
    matched_count: int = Field(default=0, ge=0)
    query_truncated: bool = False
    queried_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    notice: str = (
        "评论样本不等于独立玩家人数或代表性民调；模拟分析与真实分析严格分开。"
        "真实社区评论为空时不得用模拟内容或游戏新闻补足。"
    )
    errors: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def preserve_result_scope(self):
        if self.status in {"success", "mock_analysis"}:
            if (self.result is None or self.result.status != self.status
                    or self.result.game_name != self.game_name or self.result.is_mock != self.is_mock):
                raise ValueError("洞察服务结果的状态、游戏和真实性必须一致")
        return self


def analyze_stored_player_insights(
    query: PlayerInsightQuery | dict, *, engine: Engine | None = None, allow_mock: bool = False,
) -> PlayerInsightReport:
    """Analyze one game and one truth scope; never implicitly switch between real and mock data."""
    try:
        if type(allow_mock) is not bool:
            raise ValueError("allow_mock must be bool")
        options = PlayerInsightQuery.model_validate(query.model_dump() if isinstance(query, PlayerInsightQuery) else query)
    except Exception as error:
        logger.warning("玩家洞察查询无效 type=%s", type(error).__name__)
        return PlayerInsightReport(status="error", game_name="未知", is_mock=False,
                                   errors=["查询条件无效，请检查游戏、时间和数据范围。"])
    is_mock = options.data_scope == "mock"
    if is_mock and not allow_mock:
        logger.info("Stored player insight mock analysis skipped without explicit opt-in")
        return PlayerInsightReport(status="unavailable", game_name=options.game_name, is_mock=True,
            errors=["模拟分析默认关闭；显式设置 allow_mock=True 后结果仍只用于演示。"])
    try:
        if engine is None and not get_settings().database_path.is_file():
            raise FileNotFoundError("An existing database is required")
        statement = select(ContentRecord, cast(ContentRecord.is_mock, Integer).label("mock_flag")).where(
            ContentRecord.game_name == options.game_name,
            ContentRecord.source_type == "community",
            ContentRecord.is_mock.is_(is_mock),
        )
        active_engine = engine if engine is not None else get_engine()
        selected_rows = []
        with Session(active_engine) as session:
            for row, flag in session.execute(statement):
                if flag not in (0, 1) or bool(flag) is not is_mock:
                    raise ValueError("Invalid stored provenance")
                # Compare UTC datetimes rather than differently formatted legacy SQLite text.
                if options.published_from and row.published_at < options.published_from:
                    continue
                if options.published_to and row.published_at > options.published_to:
                    continue
                if options.collected_to and row.collected_at > options.collected_to:
                    continue
                selected_rows.append((row.id, dict(
                    source_name=row.source_name, external_id=row.external_id, source_url=row.source_url,
                    title=row.title, content=row.content, game_name=row.game_name, app_id=row.app_id,
                    source_type=row.source_type, like_count=row.like_count, comment_count=row.comment_count,
                    topic_category=row.topic_category, sentiment=row.sentiment, published_at=row.published_at,
                    collected_at=row.collected_at, is_mock=bool(flag),
                )))
        selected_rows.sort(key=lambda pair: (pair[1]["published_at"], -pair[0]), reverse=True)
        matched_count = len(selected_rows)
        rows = [values for _, values in selected_rows[:MAX_QUERY_COMMENTS]]
    except Exception as error:
        logger.warning("玩家洞察数据库查询失败 type=%s", type(error).__name__)
        return PlayerInsightReport(status="error", game_name=options.game_name, is_mock=is_mock,
                                   errors=["读取社区评论失败，请检查数据库连接和字段结构。"])
    if not rows:
        logger.info("Stored player insight insufficient data is_mock=%s", is_mock)
        message = ("数据不足：SQLite 中没有该游戏的真实社区评论。RSS/Steam 新闻和模拟讨论不会替代真实评论。"
                   if not is_mock else "数据不足：SQLite 中没有该游戏的模拟社区评论。")
        return PlayerInsightReport(status="insufficient_data", game_name=options.game_name,
                                   is_mock=is_mock, errors=[message])
    try:
        result = analyze_player_comments(rows, allow_mock=allow_mock, max_comments=options.max_comments)
    except Exception as error:
        logger.warning("玩家洞察处理异常 type=%s", type(error).__name__)
        return PlayerInsightReport(status="error", game_name=options.game_name, is_mock=is_mock,
            matched_count=matched_count, errors=["社区洞察处理失败，未生成替代分析。"])
    status = result.status if result.status in {"success", "mock_analysis", "insufficient_data", "unavailable"} else "error"
    logger.info("Stored player insight matched=%s truncated=%s status=%s is_mock=%s",
                matched_count, matched_count > MAX_QUERY_COMMENTS, status, is_mock)
    return PlayerInsightReport(status=status, game_name=options.game_name, is_mock=is_mock,
                               result=result, matched_count=matched_count, errors=result.errors,
                               query_truncated=matched_count > MAX_QUERY_COMMENTS)
