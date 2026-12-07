"""Read-only projections for the expanded workbench; never perform model calls on load."""

from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
import logging

import pandas as pd
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.engine import Engine

from analyzers.hotspot_analyzer import classify_topic
from services.data_fusion_service import FusionQuery, query_fused_data
from services.hotspot_service import HotspotReport, WINDOWS, analyze_hotspots
from utils.normalizer import ContentItem

logger = logging.getLogger(__name__)


class WorkbenchError(RuntimeError):
    """Safe display message; underlying exception values never reach the page."""


def evaluation_time() -> datetime:
    return datetime.now(UTC)


def data_revision(engine: Engine, frame: pd.DataFrame) -> str:
    """Hash every displayed field, not just row count; distinguish different SQLite databases."""
    payload = str(engine.url) + frame.to_json(date_format="iso", date_unit="us", orient="split")
    return sha256(payload.encode("utf-8")).hexdigest()


def load_hotspot_report(engine: Engine, *, game: str | None, window: str, scope: str) -> HotspotReport:
    try:
        report = analyze_hotspots({"game_name": game, "window": window, "data_scope": scope,
                                   "as_of": evaluation_time(), "limit": 2000}, engine=engine)
        if report.status != "success":
            raise WorkbenchError("热点数据暂时不可用，请刷新或检查数据库和评分配置。")
        return report
    except Exception as error:
        logger.error("Workbench hotspot query failed type=%s", type(error).__name__)
        raise WorkbenchError("热点数据暂时不可用，请刷新或检查数据库和评分配置。") from None


def load_window_items(engine: Engine, *, game: str | None, window: str, scope: str,
                       source_type: str | None = None) -> tuple[list[ContentItem], bool]:
    try:
        as_of = evaluation_time()
        query = FusionQuery(game_name=game, source_type=source_type, data_scope=scope,
                            published_from=as_of-WINDOWS[window], published_to=as_of, limit=2000)
        result = query_fused_data(query, engine=engine)
        if result.status != "success":
            raise WorkbenchError("资料读取失败，请检查数据库后重试。")
        return [item for item in result.items if item.collected_at <= as_of], result.truncated
    except Exception as error:
        logger.error("Workbench window query failed type=%s", type(error).__name__)
        raise WorkbenchError("资料读取失败，请检查数据库后重试。") from None


class TrendPoint(BaseModel):
    bucket: AwareDatetime
    topic_category: str
    count: int = Field(ge=0)


class TrendView(BaseModel):
    points: list[TrendPoint] = Field(default_factory=list)
    records: list[ContentItem] = Field(default_factory=list)
    is_mock: bool
    truncated: bool = False
    notice: str = "仅为当前 SQLite 中已采集资讯的发布时间分布；零条表示库内没有记录，不证明该时段无讨论。"


def load_trend_view(engine: Engine, *, game: str | None, window: str, scope: str,
                    topic: str | None = None) -> TrendView:
    items, truncated = load_window_items(engine, game=game, window=window, scope=scope)
    period = "h" if window == "24h" else "D"
    counts: Counter = Counter()
    records = []
    for item in items:
        category = classify_topic(item).topic_category
        if topic and category != topic:
            continue
        bucket = pd.Timestamp(item.published_at).tz_convert("Asia/Shanghai").floor(period)
        counts[bucket, category] += 1
        records.append(item)
    points = []
    if counts:
        as_of = pd.Timestamp(evaluation_time()).tz_convert("Asia/Shanghai")
        buckets = pd.date_range((as_of-WINDOWS[window]).floor(period), as_of.floor(period), freq=period)
        for category in sorted({category for _, category in counts}):
            for bucket in buckets:
                points.append(TrendPoint(bucket=bucket.to_pydatetime(), topic_category=category,
                                         count=counts[bucket, category]))
    return TrendView(points=points, records=records, is_mock=scope == "mock", truncated=truncated)
