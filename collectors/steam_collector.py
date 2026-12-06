"""Collect Steam news, not player discussions; never substitute mock responses."""

from datetime import UTC, datetime
import logging
import time
from typing import Any

from pydantic import BaseModel, Field, HttpUrl, ValidationError, computed_field
import requests

from config import get_settings
from utils.normalizer import ContentItem

logger = logging.getLogger(__name__)

STEAM_NEWS_URL = "https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/"
STEAM_GAMES: dict[int, str] = {
    730: "CS2",
    570: "Dota 2",
    578080: "PUBG",
    1172470: "Apex Legends",
    413150: "Stardew Valley",
}
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class SteamFetchResult(BaseModel):
    """Counts describe news items; failed HTTP requests are counted separately.

    On a failed request, received_count and failed_count remain zero because the
    number of available news items is unknown. See request_failed and errors.
    """

    app_id: int | None = None
    game_name: str = "未知游戏"
    items: list[ContentItem] = Field(default_factory=list)
    received_count: int = 0
    failed_count: int = 0
    duplicate_count: int = 0
    request_failed: bool = False
    attempts: int = 0
    errors: list[str] = Field(default_factory=list)

    @computed_field
    @property
    def success_count(self) -> int:
        return len(self.items)


class _NewsParams(BaseModel):
    appid: int = Field(strict=True, gt=0, le=2**32 - 1)
    count: int = Field(strict=True, gt=0, le=2**32 - 1)
    maxlength: int = Field(strict=True, ge=0, le=2**32 - 1)


class _AppNews(BaseModel):
    appid: int
    newsitems: list[Any]


class _NewsEnvelope(BaseModel):
    appnews: _AppNews


class _NewsItem(BaseModel):
    gid: str = Field(min_length=1)
    title: str
    contents: str = ""
    url: HttpUrl
    date: int = Field(ge=0)
    appid: int | None = None


def _validation_message(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(map(str, detail['loc']))}: {detail['msg']}"
        for detail in error.errors(include_input=False)
    )


def _finish(result: SteamFetchResult) -> SteamFetchResult:
    logger.info(
        "Steam 新闻采集 game=%s app_id=%s 收到=%s 成功=%s 无效=%s 重复=%s 请求失败=%s 尝试=%s",
        result.game_name, result.app_id, result.received_count, result.success_count,
        result.failed_count, result.duplicate_count, result.request_failed, result.attempts,
    )
    return result


def fetch_steam_news(app_id: int, count: int = 10, *, maxlength: int = 0) -> SteamFetchResult:
    """Fetch and normalize recent news without writing to the database.

    maxlength=0 requests full contents. Steam may return fewer items than count.
    Connection errors, timeouts, 429 and selected 5xx statuses are retried with
    bounded exponential backoff. Other HTTP errors and invalid JSON fail clearly.
    This public news endpoint does not send or require a Steam API key.
    """
    result = SteamFetchResult()
    try:
        params = _NewsParams(appid=app_id, count=count, maxlength=maxlength)
        settings = get_settings()
    except (ValidationError, OSError) as error:
        detail = _validation_message(error) if isinstance(error, ValidationError) else str(error)
        result.request_failed = True
        result.errors.append(f"Steam 采集参数或配置无效：{detail}")
        logger.error(result.errors[-1])
        return _finish(result)

    result.app_id = params.appid
    result.game_name = STEAM_GAMES.get(app_id, f"Steam App {app_id}")
    payload: Any = None
    with requests.Session() as session:
        for attempt in range(1, settings.steam_max_retries + 2):
            result.attempts = attempt
            try:
                with session.get(
                    STEAM_NEWS_URL,
                    params=params.model_dump(),
                    timeout=(settings.steam_connect_timeout_seconds, settings.http_timeout_seconds),
                    headers={"User-Agent": "GameTrendAgent/0.1"},
                ) as response:
                    response.raise_for_status()
                    try:
                        payload = response.json()
                    except ValueError:
                        result.request_failed = True
                        result.errors.append(f"Steam 返回了无效 JSON（AppID {app_id}）。")
                        logger.error(result.errors[-1])
                        return _finish(result)
                break
            except requests.RequestException as error:
                status = error.response.status_code if error.response is not None else None
                retryable = isinstance(error, (requests.Timeout, requests.ConnectionError)) or (
                    status in RETRYABLE_STATUS_CODES
                )
                detail = f"HTTP {status}" if status is not None else f"{type(error).__name__}: {error}"
                if retryable and attempt <= settings.steam_max_retries:
                    delay = min(settings.steam_retry_backoff_seconds * 2 ** (attempt - 1), 30)
                    logger.warning(
                        "Steam 请求失败 app_id=%s attempt=%s error=%s，%s 秒后重试",
                        app_id, attempt, detail, delay,
                    )
                    time.sleep(delay)
                    continue
                result.request_failed = True
                result.errors.append(
                    f"Steam 新闻请求失败（AppID {app_id}，尝试 {attempt} 次）：{detail}"
                )
                logger.error(result.errors[-1])
                return _finish(result)

    try:
        news = _NewsEnvelope.model_validate(payload).appnews
        if news.appid != app_id:
            raise ValueError(f"响应 AppID {news.appid} 与请求 {app_id} 不一致")
    except (ValidationError, ValueError) as error:
        detail = _validation_message(error) if isinstance(error, ValidationError) else str(error)
        result.request_failed = True
        result.errors.append(f"Steam 响应结构无效：{detail}")
        logger.error(result.errors[-1])
        return _finish(result)

    result.received_count = len(news.newsitems)
    seen_urls: set[str] = set()
    for position, raw_item in enumerate(news.newsitems, start=1):
        try:
            item = _NewsItem.model_validate(raw_item)
            if item.appid is not None and item.appid != app_id:
                raise ValueError(f"新闻 AppID {item.appid} 与请求 {app_id} 不一致")
            content = ContentItem(
                source_name="Steam",
                external_id=f"{app_id}:{item.gid}",
                source_url=item.url,
                title=item.title,
                content=item.contents,
                published_at=datetime.fromtimestamp(item.date, UTC),
                game_name=result.game_name,
                app_id=app_id,
                is_mock=False,
            )
        except (ValidationError, ValueError, OverflowError, OSError) as error:
            detail = _validation_message(error) if isinstance(error, ValidationError) else str(error)
            result.failed_count += 1
            result.errors.append(f"第 {position} 条 Steam 新闻无效：{detail}")
            logger.warning("app_id=%s %s", app_id, result.errors[-1])
            continue
        url = str(content.source_url)
        if url in seen_urls:
            result.duplicate_count += 1
            continue
        seen_urls.add(url)
        result.items.append(content)
    return _finish(result)
