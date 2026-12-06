"""Configured RSS/Atom collection; download with requests, parse local bytes only."""

import argparse
import calendar
from datetime import UTC, datetime
from hashlib import sha256
import json
import logging
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import feedparser
from feedparser.exceptions import CharacterEncodingOverride, NonXMLContentType
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError, computed_field
import requests
import yaml

from config import PROJECT_ROOT, get_settings
from utils.normalizer import ContentItem

logger = logging.getLogger(__name__)
MAX_FEED_BYTES = 5 * 1024 * 1024
MAX_ITEMS_PER_SOURCE = 100


class RSSSource(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)

    name: str = Field(min_length=1, max_length=100)
    url: HttpUrl
    enabled: bool = Field(default=True, strict=True)
    category: str = Field(min_length=1, max_length=100)


class RSSConfigResult(BaseModel):
    config_path: Path
    sources: list[RSSSource] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class RSSFetchResult(BaseModel):
    source: RSSSource
    items: list[ContentItem] = Field(default_factory=list)
    received_count: int = 0
    processed_count: int = 0
    limited_count: int = 0
    duplicate_count: int = 0
    skipped_count: int = 0
    failed_count: int = 0
    source_failed: bool = False
    disabled: bool = False
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @computed_field
    @property
    def success_count(self) -> int:
        return len(self.items)


class RSSCollectionResult(BaseModel):
    config_path: Path
    results: list[RSSFetchResult] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @computed_field
    @property
    def success_count(self) -> int:
        return sum(result.success_count for result in self.results)

    @computed_field
    @property
    def failed_source_count(self) -> int:
        return sum(result.source_failed for result in self.results)


def _validation_message(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(map(str, detail['loc']))}: {detail['msg']}"
        for detail in error.errors(include_input=False)
    )


def _finish(result: RSSFetchResult) -> RSSFetchResult:
    for error in result.errors:
        logger.error("RSS source=%s %s", result.source.name, error)
    for warning in result.warnings:
        logger.warning("RSS source=%s %s", result.source.name, warning)
    logger.info(
        "RSS 采集 source=%s 收到=%s 成功=%s 跳过=%s 无效=%s 重复=%s 超限=%s 来源失败=%s 停用=%s",
        result.source.name, result.received_count, result.success_count, result.skipped_count,
        result.failed_count, result.duplicate_count, result.limited_count,
        result.source_failed, result.disabled,
    )
    return result


def _validate_limit(max_items: int) -> None:
    if type(max_items) is not int or not 1 <= max_items <= MAX_ITEMS_PER_SOURCE:
        raise ValueError(f"每个 RSS 来源的条数上限必须为 1–{MAX_ITEMS_PER_SOURCE} 的整数")


def load_rss_sources(config_path: str | Path | None = None) -> RSSConfigResult:
    """Safely load YAML, reporting invalid entries without losing valid sources."""
    result = RSSConfigResult(config_path=PROJECT_ROOT / "config" / "rss_sources.yaml")
    try:
        path = get_settings().rss_sources_path if config_path is None else Path(config_path).expanduser()
        result.config_path = (path if path.is_absolute() else PROJECT_ROOT / path).resolve()
        document = yaml.safe_load(result.config_path.read_text(encoding="utf-8"))
        if document is None:
            document = {"sources": []}
        if not isinstance(document, dict) or set(document) != {"sources"} or not isinstance(document["sources"], list):
            raise ValueError("RSS 配置必须包含 sources 列表，例如 sources: []")
    except (OSError, UnicodeError, yaml.YAMLError, ValueError) as error:
        result.errors.append(f"RSS 配置加载失败（{result.config_path}）：{error}")
        logger.error(result.errors[-1])
        return result

    seen_names: set[str] = set()
    seen_urls: set[str] = set()
    for position, raw_source in enumerate(document["sources"], start=1):
        try:
            source = RSSSource.model_validate(raw_source)
            if source.name.casefold() in seen_names or str(source.url) in seen_urls:
                raise ValueError("来源名称或 RSS URL 重复")
        except (ValidationError, ValueError) as error:
            detail = _validation_message(error) if isinstance(error, ValidationError) else str(error)
            result.errors.append(f"第 {position} 个 RSS 来源配置无效：{detail}")
            logger.error(result.errors[-1])
            continue
        seen_names.add(source.name.casefold())
        seen_urls.add(str(source.url))
        result.sources.append(source)
    return result


def parse_rss_feed(
    content: bytes | str, source: RSSSource, *, max_items: int = 20,
    document_url: str | None = None,
) -> RSSFetchResult:
    """Parse already-downloaded XML; never allow feedparser to fetch a URL.

    Missing summaries become empty strings. Items without a valid original link
    or an actual publication timestamp are skipped, never given invented values.
    """
    result = RSSFetchResult(source=source, disabled=not source.enabled)
    if result.disabled:
        return _finish(result)
    try:
        _validate_limit(max_items)
        raw = content.encode("utf-8") if isinstance(content, str) else content
        if not isinstance(raw, bytes) or not raw or len(raw) > MAX_FEED_BYTES:
            raise ValueError("RSS 内容必须是非空 XML，大小不得超过 5 MiB")
        parsed = feedparser.parse(raw, response_headers={
            "content-location": document_url or str(source.url),
            # Local XML parsing hint; version/bozo checks below still reject HTML.
            "content-type": "application/xml",
        })
        if not parsed.get("version", "").startswith(("rss", "atom")):
            raise ValueError("返回内容不是可识别的 RSS/Atom；普通网页不能作为订阅源")
        if parsed.get("bozo"):
            problem = parsed.get("bozo_exception")
            if isinstance(problem, (CharacterEncodingOverride, NonXMLContentType)):
                result.warnings.append(f"订阅编码或响应类型不规范，已由 feedparser 解析：{problem}")
            else:
                raise ValueError(f"RSS/Atom XML 无效：{problem}")
    except Exception as error:
        result.source_failed = True
        result.errors.append(f"RSS 解析失败：{type(error).__name__}: {error}")
        return _finish(result)

    entries = parsed.get("entries", [])
    result.received_count = len(entries)
    result.processed_count = min(len(entries), max_items)
    result.limited_count = len(entries) - result.processed_count
    seen_urls: set[str] = set()
    for position, entry in enumerate(entries[:max_items], start=1):
        # feedparser may synthesize entry.link from a GUID; only use explicit
        # article links, so an opaque identifier cannot become an invented URL.
        link = next((candidate.get("href") for candidate in entry.get("links", [])
                     if candidate.get("rel", "alternate") == "alternate" and candidate.get("href")), None)
        try:
            if not isinstance(link, str) or not link.strip():
                raise ValueError("missing link")
            source_url = HttpUrl(urljoin(document_url or str(source.url), link.strip()))
        except (ValidationError, ValueError):
            result.skipped_count += 1
            result.warnings.append(f"第 {position} 条缺少有效 HTTP(S) 原始链接，已跳过")
            continue

        published = entry.get("published_parsed")
        try:
            if published is None:
                raise ValueError("missing publication date")
            published_at = datetime.fromtimestamp(calendar.timegm(published), UTC)
        except (ValueError, TypeError, OverflowError, OSError):
            result.skipped_count += 1
            result.warnings.append(f"第 {position} 条缺少可解析的发布时间，已跳过；不以采集时间替代")
            continue

        try:
            item = ContentItem(
                source_name=source.name, source_url=source_url,
                external_id=f"rss:{sha256(str(source_url).encode('utf-8')).hexdigest()}",
                title=entry.get("title", ""), content=entry.get("summary") or "",
                published_at=published_at, is_mock=False,
            )
        except ValidationError as error:
            result.failed_count += 1
            result.errors.append(f"第 {position} 条 RSS 新闻无效：{_validation_message(error)}")
            continue
        url = str(item.source_url)
        if url in seen_urls:
            result.duplicate_count += 1
            continue
        seen_urls.add(url)
        result.items.append(item)
    return _finish(result)


def fetch_rss_news(source: RSSSource, *, max_items: int | None = None) -> RSSFetchResult:
    """Download a source with separate connection/read timeouts and a byte cap."""
    result = RSSFetchResult(source=source, disabled=not source.enabled)
    if result.disabled:
        return _finish(result)
    try:
        settings = get_settings()
        limit = settings.rss_max_items_per_source if max_items is None else max_items
        _validate_limit(limit)
        with requests.get(
            str(source.url), stream=True,
            timeout=(settings.rss_connect_timeout_seconds, settings.http_timeout_seconds),
            headers={"User-Agent": "GameTrendAgent/0.1", "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"},
        ) as response:
            response.raise_for_status()
            chunks: list[bytes] = []
            size = 0
            for chunk in response.iter_content(chunk_size=65536):
                size += len(chunk)
                if size > MAX_FEED_BYTES:
                    raise ValueError("RSS 下载超过 5 MiB 上限，已停止")
                chunks.append(chunk)
            return parse_rss_feed(
                b"".join(chunks), source, max_items=limit, document_url=response.url,
            )
    except (requests.RequestException, OSError, ValueError) as error:
        result.source_failed = True
        result.errors.append(f"RSS 采集失败：{type(error).__name__}: {error}")
        return _finish(result)


def collect_rss_sources(
    config_path: str | Path | None = None, *, max_items: int | None = None,
) -> RSSCollectionResult:
    """Collect independently and deduplicate original URLs across all sources."""
    config = load_rss_sources(config_path)
    result = RSSCollectionResult(config_path=config.config_path, errors=list(config.errors))
    if not config.sources and not config.errors:
        message = "RSS 来源配置为空；请添加已核验的 RSS/Atom URL 后再采集。"
        result.warnings.append(message)
        logger.info(message)
    seen_urls: set[str] = set()
    for source in config.sources:
        fetched = fetch_rss_news(source, max_items=max_items)
        unique_items = []
        for item in fetched.items:
            url = str(item.source_url)
            if url in seen_urls:
                fetched.duplicate_count += 1
            else:
                seen_urls.add(url)
                unique_items.append(item)
        fetched.items = unique_items
        result.results.append(fetched)
    logger.info("RSS 批次采集 成功新闻=%s 失败来源=%s", result.success_count, result.failed_source_count)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="按 YAML 配置独立采集 RSS/Atom 新闻")
    parser.add_argument("--config", help="RSS YAML 配置路径，默认使用 RSS_SOURCES_PATH")
    parser.add_argument("--limit", type=int, help="每个来源最多处理的条目数，1–100")
    parser.add_argument("--save", action="store_true", help="将有效新闻写入 SQLite")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    result = collect_rss_sources(arguments.config, max_items=arguments.limit)
    report: dict[str, Any] = result.model_dump(mode="json", exclude={"results": {"__all__": {"items"}}})
    storage_failed = False
    if arguments.save:
        from services.ingestion_service import save_news_items

        storage = save_news_items([item for fetched in result.results for item in fetched.items])
        report["storage"] = storage.model_dump(mode="json")
        storage_failed = bool(storage.failed_count)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(bool(result.errors or result.failed_source_count or storage_failed
                    or any(fetched.failed_count for fetched in result.results)))


if __name__ == "__main__":
    raise SystemExit(main())
