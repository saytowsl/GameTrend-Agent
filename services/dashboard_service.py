"""Read-only dashboard projections and safe presentation of collection reports."""

from datetime import datetime
import logging
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlsplit

import pandas as pd
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from config import PROJECT_ROOT, Settings
from database.models import ContentRecord
from services.ingestion_service import CollectionReport
from utils.normalizer import ContentItem, normalize_content_item

logger = logging.getLogger(__name__)
DISPLAY_TIMEZONE = "Asia/Shanghai"
CHANNEL_COLORS = {"Steam": "#B8F34A", "RSS": "#48CEC1", "模拟社区": "#F6B85D", "其他": "#8B9BB0"}


def classify_source(item: ContentItem) -> str:
    if item.is_mock:
        return "模拟社区" if item.source_type == "community" else "其他"
    if item.source_type == "news":
        return "Steam" if item.source_name == "Steam" else "RSS"
    return "其他"


def load_dashboard_data(engine: Engine) -> pd.DataFrame:
    """Read SQLite rows; normalize display text without rewriting stored rows."""
    values = []
    with Session(engine) as session:
        for row in session.scalars(select(ContentRecord).order_by(ContentRecord.published_at.desc(), ContentRecord.id.desc())):
            item = normalize_content_item(ContentItem.model_validate(row))
            values.append({"id": row.id, **item.model_dump(mode="json"), "channel": classify_source(item)})
    frame = pd.DataFrame(values, columns=["id", *ContentItem.model_fields, "channel"])
    for column in ("published_at", "collected_at"):
        frame[column] = pd.to_datetime(frame[column], utc=True, format="ISO8601")
    frame["is_mock"] = frame["is_mock"].astype(bool)
    frame["game_name"] = frame["game_name"].fillna("未关联游戏")
    return frame


def load_collection_reports(database_path: str, candidates: list[Path] | None = None,
                             *, session_report: dict | None = None) -> list[CollectionReport]:
    """Ignore reports belonging to integration-test or other SQLite databases."""
    target = Path(database_path).resolve()
    if candidates is None:
        candidates = list((PROJECT_ROOT / "data" / "reports").glob("ingestion_*.json"))
        legacy = PROJECT_ROOT / "data" / "ingestion_report.json"
        if legacy.is_file():
            candidates.append(legacy)
    reports = {}
    for path in candidates[-200:]:
        try:
            if path.stat().st_size > 1024 * 1024:
                continue
            report = CollectionReport.model_validate_json(path.read_text(encoding="utf-8"))
            if report.database_path and Path(report.database_path).resolve() == target and report.finished_at:
                reports[report.task_id] = report
        except (OSError, ValueError, ValidationError):
            logger.warning("Dashboard ignored an unreadable or invalid collection report")
    if session_report:
        try:
            report = CollectionReport.model_validate(session_report)
            if report.database_path and Path(report.database_path).resolve() == target and report.finished_at:
                reports[report.task_id] = report
        except (ValueError, ValidationError):
            logger.warning("Dashboard ignored an invalid session collection report")
    return sorted(reports.values(), key=lambda report: report.finished_at, reverse=True)


def latest_collection_time(frame: pd.DataFrame, reports: list[CollectionReport]) -> tuple[datetime | None, bool]:
    if reports:
        return max(report.finished_at for report in reports if report.finished_at), True
    real = frame.loc[~frame["is_mock"]]
    if not real.empty:
        return real["collected_at"].max().to_pydatetime(), False
    return None, False  # Fixed mock timestamps are not actual execution times.


def filter_records(frame: pd.DataFrame, *, games=(), sources=(), start=None, end=None,
                   keyword: str = "", scope: str = "全部记录") -> pd.DataFrame:
    result = frame.copy()
    if scope == "仅真实数据":
        result = result.loc[~result["is_mock"]]
    elif scope == "仅模拟数据":
        result = result.loc[result["is_mock"]]
    if games:
        result = result.loc[result["game_name"].isin(games)]
    if sources:
        result = result.loc[result["source_name"].isin(sources)]
    local_dates = result["published_at"].dt.tz_convert(DISPLAY_TIMEZONE).dt.date
    if start is not None:
        result = result.loc[local_dates >= start]
        local_dates = result["published_at"].dt.tz_convert(DISPLAY_TIMEZONE).dt.date
    if end is not None:
        result = result.loc[local_dates <= end]
    if keyword.strip() and not result.empty:
        search = result[["title", "content", "game_name", "source_name"]].fillna("").agg(" ".join, axis=1)
        result = result.loc[search.str.contains(keyword.strip(), case=False, regex=False, na=False)]
    return result.sort_values(["published_at", "id"], ascending=[False, False]).copy()


def source_counts(frame: pd.DataFrame) -> dict[str, int]:
    return {channel: int((frame["channel"] == channel).sum()) for channel in CHANNEL_COLORS}


def safe_text(value, settings: Settings) -> str:
    text = "" if value is None else str(value)
    for field in ("steam_api_key", "openai_api_key", "llm_api_key"):
        secret = getattr(settings, field, None)
        if secret and secret.get_secret_value():
            text = text.replace(secret.get_secret_value(), "[已隐藏]")
    text = re.sub(r"(?i)([?&](?:api[_-]?key|key|token|access_token)=)[^&#\s\"']+", r"\1[已隐藏]", text)
    return re.sub(r"(?i)(\b(?:api[_-]?key|authorization|access[_-]?token)\s*[=:]\s*)[^\s,;\"']+",
                  r"\1[已隐藏]", text)


def safe_url(value, settings: Settings) -> str | None:
    if value is None or not isinstance(value, str) or not value:
        return None
    try:
        parts = urlsplit(value)
        sensitive = {"apikey", "api_key", "key", "token", "access_token", "authorization"}
        if parts.scheme not in {"http", "https"} or not parts.netloc or parts.username or parts.password:
            return None
        if any(key.lower().replace("-", "_") in sensitive for key, _ in parse_qsl(parts.query)):
            return None
        return value if safe_text(value, settings) == value else None
    except ValueError:
        return None
