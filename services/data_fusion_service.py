"""Read-only fusion views: preserve provenance, separate duplicates from event hints."""

from collections.abc import Mapping, Sequence
from datetime import timedelta
from difflib import SequenceMatcher
import logging
import re
from typing import Literal
import unicodedata

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, computed_field, model_validator
from sqlalchemy import Integer, cast, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from config import get_settings
from database.db import get_engine
from database.models import ContentRecord
from utils.normalizer import ContentItem, normalize_content_item

logger = logging.getLogger(__name__)
MIN_BODY_LENGTH = 80
MAX_MATCH_CHARACTERS = 8000
EVENT_WINDOW = timedelta(hours=48)
FUSION_NOTICE = (
    "记录数、去重数和可能的事件关联数均不是独立玩家讨论量。"
    "事件关联仅为规则候选，需人工核查；模拟数据及其互动数禁止用于真实趋势结论。"
)


class FusionQuery(BaseModel):
    """Publication bounds are inclusive; naive dates are rejected rather than guessed."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    game_name: str | None = Field(default=None, min_length=1)
    source_names: list[str] | None = Field(default=None, min_length=1)
    source_type: Literal["news", "community"] | None = None
    data_scope: Literal["real", "mock", "all"] = "real"
    published_from: AwareDatetime | None = None
    published_to: AwareDatetime | None = None
    limit: int = Field(default=500, ge=1, le=2000, strict=True)

    @model_validator(mode="after")
    def validate_range(self):
        if self.source_names is not None and any(not name.strip() for name in self.source_names):
            raise ValueError("来源名称不能为空")
        if self.published_from and self.published_to and self.published_from > self.published_to:
            raise ValueError("开始时间不能晚于结束时间")
        return self


class FusionRecord(BaseModel):
    """Index is local to this result; database ID is provided only for stored rows."""

    index: int
    database_id: int | None = None
    item: ContentItem


class DuplicateMatch(BaseModel):
    retained_index: int
    duplicate_index: int
    method: Literal["source_url", "title_content"]
    decision: Literal["duplicate", "candidate"]
    content_similarity: float | None = None


class EventLink(BaseModel):
    """Pairwise hints only: no transitive clustering or assertion of factual identity."""

    left_index: int
    right_index: int
    is_mock: bool = Field(strict=True)
    title_similarity: float
    content_similarity: float
    evidence: list[str]
    status: Literal["candidate"] = "candidate"


class FusionIssue(BaseModel):
    index: int | None = None
    code: Literal["invalid_record", "invalid_query", "database_error", "fusion_error"]
    message: str


class FusionResult(BaseModel):
    records: list[FusionRecord] = Field(default_factory=list)
    duplicates: list[DuplicateMatch] = Field(default_factory=list)
    event_links: list[EventLink] = Field(default_factory=list)
    issues: list[FusionIssue] = Field(default_factory=list)
    matched_count: int = 0
    truncated: bool = False
    notice: str = FUSION_NOTICE

    @computed_field
    @property
    def items(self) -> list[ContentItem]:
        """A URL-deduplicated view; originals and all source attribution stay in records."""
        excluded = {match.duplicate_index for match in self.duplicates if match.decision == "duplicate"}
        return [record.item for record in self.records if record.index not in excluded]

    @computed_field
    @property
    def real_items(self) -> list[ContentItem]:
        return [item for item in self.items if not item.is_mock]

    @computed_field
    @property
    def mock_items(self) -> list[ContentItem]:
        return [item for item in self.items if item.is_mock]

    @computed_field
    @property
    def duplicate_count(self) -> int:
        return sum(match.decision == "duplicate" for match in self.duplicates)

    @computed_field
    @property
    def status(self) -> str:
        if self.issues:
            return "partial_failure" if self.records else "failed"
        return "success"


def _issue(result: FusionResult, code: str, message: str, index: int | None = None) -> None:
    # Neither raw payloads nor database/exception strings are logged: they can contain credentials.
    result.issues.append(FusionIssue(index=index, code=code, message=message))
    logger.error("Data fusion code=%s index=%s %s", code, index, message)


def _normalize(raw: ContentItem | Mapping) -> ContentItem:
    values = raw.model_dump(mode="python") if isinstance(raw, ContentItem) else dict(raw)
    # Never infer authenticity or use the current time to fill a missing historical timestamp.
    for required in ("is_mock", "published_at", "collected_at"):
        if required not in values or values[required] is None:
            raise ValueError("Missing explicit authenticity flag or timestamp")
    if values.get("content") is None:
        values["content"] = ""
    for field in ("source_url", "game_name", "topic_category", "sentiment"):
        if isinstance(values.get(field), str) and not values[field].strip():
            values[field] = None
    # ContentItem enforces strict booleans, provenance, community mock fields and timezone awareness.
    return normalize_content_item(values)


def _key(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return "".join(char for char in normalized if char.isalnum())


def _body_key(item: ContentItem) -> str:
    return _key(item.content)


def _similarity(left: str, right: str) -> float:
    # Reject oversized bodies for fuzzy matching instead of silently comparing truncated evidence.
    if max(len(left), len(right)) > MAX_MATCH_CHARACTERS:
        return 1.0 if left == right else 0.0
    return SequenceMatcher(None, left, right, autojunk=False).ratio()


def _numbers(item: ContentItem) -> set[str]:
    return set(re.findall(r"\d+(?:[.\-]\d+)*", unicodedata.normalize("NFKC", item.title + " " + item.content)))


def _compatible(left: ContentItem, right: ContentItem) -> bool:
    if left.is_mock != right.is_mock or left.source_type != right.source_type:
        return False
    if left.game_name and right.game_name and _key(left.game_name) != _key(right.game_name):
        return False
    return not (left.app_id and right.app_id and left.app_id != right.app_id)


def _text_evidence(left: ContentItem, right: ContentItem) -> tuple[float, float] | None:
    left_body, right_body = _body_key(left), _body_key(right)
    if min(len(left_body), len(right_body)) < MIN_BODY_LENGTH:
        return None
    # Different versions/dates/scores are a strong reason to retain separate records/events.
    if _numbers(left) != _numbers(right):
        return None
    return _similarity(_key(left.title), _key(right.title)), _similarity(left_body, right_body)


def _link_records(result: FusionResult) -> None:
    representatives: list[FusionRecord] = []
    urls: dict[tuple, list[FusionRecord]] = {}
    for current in result.records:
        item = current.item
        url_key = (item.is_mock, item.source_type, str(item.source_url)) if item.source_url else None
        prior = next((row for row in urls.get(url_key, []) if _compatible(row.item, item)), None)
        if prior is not None:
            result.duplicates.append(DuplicateMatch(
                retained_index=prior.index, duplicate_index=current.index,
                method="source_url", decision="duplicate",
            ))
            continue
        if url_key is not None:
            urls.setdefault(url_key, []).append(current)
        else:
            for previous in representatives:
                other = previous.item
                if (other.source_url is not None or not _compatible(other, item)
                        or other.source_name != item.source_name or not other.game_name or not item.game_name
                        or _key(other.title) != _key(item.title)
                        or abs(other.published_at - item.published_at) > timedelta(hours=24)):
                    continue
                evidence = _text_evidence(other, item)
                if evidence and evidence[1] >= 0.97:
                    result.duplicates.append(DuplicateMatch(
                        retained_index=previous.index, duplicate_index=current.index,
                        method="title_content", decision="candidate", content_similarity=round(evidence[1], 4),
                    ))
                    break
        representatives.append(current)

    # Compare retained records across different sources only; do not merge based on a chain of links.
    for position, left in enumerate(representatives):
        for right in representatives[position + 1:]:
            a, b = left.item, right.item
            if (a.is_mock != b.is_mock or a.source_name == b.source_name
                    or not a.game_name or not b.game_name or _key(a.game_name) != _key(b.game_name)
                    or (a.app_id and b.app_id and a.app_id != b.app_id)
                    or abs(a.published_at - b.published_at) > EVENT_WINDOW):
                continue
            evidence = _text_evidence(a, b)
            if evidence and evidence[0] >= 0.8 and evidence[1] >= 0.85:
                result.event_links.append(EventLink(
                    left_index=left.index, right_index=right.index, is_mock=a.is_mock,
                    title_similarity=round(evidence[0], 4), content_similarity=round(evidence[1], 4),
                    evidence=["same_known_game", "within_48_hours", "similar_title_and_body", "matching_numeric_anchors"],
                ))


def fuse_content_items(items: Sequence[ContentItem | dict]) -> FusionResult:
    """Normalize in memory, retain originals, and identify duplicates/event candidates.

    No collection, SQL writes or LLM calls. is_mock must be explicitly supplied in raw dictionaries.
    URL matches are collapsed only in the items view; fuzzy no-URL matches require human review.
    """
    result = FusionResult()
    try:
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
            raise TypeError("Expected a sequence of content items")
        result.matched_count = len(items)
        for index, raw in enumerate(items):
            try:
                result.records.append(FusionRecord(index=index, item=_normalize(raw)))
            except Exception as error:
                fields = ", ".join(".".join(map(str, detail["loc"])) for detail in error.errors(
                    include_input=False, include_context=False,
                )) if isinstance(error, ValidationError) else type(error).__name__
                _issue(result, "invalid_record", "内容清洗/校验失败（字段或错误类型：" + fields + "）。", index)
        _link_records(result)
    except Exception as error:
        _issue(result, "fusion_error", f"融合处理失败（{type(error).__name__}）。")
    logger.info("Fusion records=%s duplicates=%s event_candidates=%s issues=%s",
                len(result.records), result.duplicate_count, len(result.event_links), len(result.issues))
    return result


def query_fused_data(
    query: FusionQuery | dict | None = None, *, engine: Engine | None = None,
) -> FusionResult:
    """Read existing SQLite without initialization/schema changes; default is real data only.

    Source/game filters run in SQL. UTC publication bounds and sorting run after normalization to
    handle existing SQLite timestamps with mixed fractional precision exactly. limit is applied
    before pairwise matching; matched_count/truncated describe the unpaginated filtered records.
    """
    result = FusionResult()
    try:
        payload = query.model_dump() if isinstance(query, FusionQuery) else ({} if query is None else query)
        options = FusionQuery.model_validate(payload)
    except Exception as error:
        _issue(result, "invalid_query", f"查询参数无效，请检查筛选字段、时间范围和时区（{type(error).__name__}）。")
        return result
    try:
        if engine is None and not get_settings().database_path.is_file():
            raise FileNotFoundError("Existing database required")
        active_engine = engine if engine is not None else get_engine()
        statement = select(ContentRecord, cast(ContentRecord.is_mock, Integer).label("mock_flag"))
        if options.game_name:
            statement = statement.where(ContentRecord.game_name == options.game_name)
        if options.source_names:
            statement = statement.where(ContentRecord.source_name.in_(options.source_names))
        if options.source_type:
            statement = statement.where(ContentRecord.source_type == options.source_type)
        if options.data_scope != "all":
            statement = statement.where(ContentRecord.is_mock.is_(options.data_scope == "mock"))
        records: list[tuple[int, ContentItem]] = []
        with Session(active_engine) as session:
            for index, (row, mock_flag) in enumerate(session.execute(statement)):
                try:
                    if mock_flag not in (0, 1):
                        raise ValueError("Invalid stored authenticity flag")
                    values = {name: getattr(row, name) for name in ContentItem.model_fields}
                    values["is_mock"] = bool(mock_flag)
                    item = _normalize(values)
                    if options.published_from and item.published_at < options.published_from:
                        continue
                    if options.published_to and item.published_at > options.published_to:
                        continue
                    records.append((row.id, item))
                except Exception as error:
                    _issue(result, "invalid_record", f"数据库记录清洗/校验失败（{type(error).__name__}）。", index)
        records.sort(key=lambda pair: (pair[1].published_at, -pair[0]), reverse=True)
        fused = FusionResult(records=[
            FusionRecord(index=index, database_id=database_id, item=item)
            for index, (database_id, item) in enumerate(records[:options.limit])
        ])
        _link_records(fused)
        fused.matched_count = len(records)
        fused.truncated = len(records) > options.limit
        fused.issues = result.issues + fused.issues
        logger.info("Fusion query matched=%s returned=%s truncated=%s issues=%s",
                    fused.matched_count, len(fused.records), fused.truncated, len(fused.issues))
        return fused
    except Exception as error:
        _issue(result, "database_error", f"SQLite 融合查询失败，请检查数据库路径和表结构（{type(error).__name__}）。")
        return result
