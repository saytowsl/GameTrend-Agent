"""Store validated content and separate real analysis data from mock demos."""

import argparse
from collections.abc import Callable
from datetime import UTC, datetime
import logging
from pathlib import Path
import tempfile
from typing import Any, Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, Field, ValidationError, computed_field
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from collectors.mock_collector import DEFAULT_REFERENCE_TIME, MOCK_NOTICE, generate_mock_discussions
from collectors.rss_collector import fetch_rss_news, load_rss_sources
from collectors.steam_collector import STEAM_GAMES, SteamFetchResult, fetch_steam_news
from config import PROJECT_ROOT, get_settings
from database.db import get_engine, get_session, init_db
from database.models import ContentRecord
from utils.normalizer import ContentItem, normalize_content_item

logger = logging.getLogger(__name__)


class IngestionResult(BaseModel):
    normalized_count: int = 0
    inserted_count: int = 0
    duplicate_count: int = 0
    failed_count: int = 0
    validation_failed_count: int = 0
    write_failed_count: int = 0
    errors: list[str] = Field(default_factory=list)


class SteamIngestionResult(BaseModel):
    collection: SteamFetchResult
    storage: IngestionResult


def _error_message(error: Exception) -> str:
    if isinstance(error, ValidationError):
        return "; ".join(f"{'.'.join(map(str, detail['loc']))}: {detail['msg']}"
                         for detail in error.errors(include_input=False))[:500]
    if isinstance(error, DBAPIError):
        return f"{type(error).__name__}: {error.orig}"[:500]
    return f"{type(error).__name__}: {error}"[:500]


def save_content_items(
    items: list[ContentItem | dict], engine: Engine | None = None, *,
    expected_is_mock: bool | None = None,
) -> IngestionResult:
    """Commit each item separately; conflicts skip existing URLs or source IDs.

    The unique URL index also prevents duplicate rows across separate runs and
    concurrent SQLite writers. SQL errors are reported without inventing data.
    """
    result = IngestionResult()
    normalized = []
    seen: set[tuple] = set()
    for position, raw_item in enumerate(items, start=1):
        try:
            item = normalize_content_item(raw_item)
            if expected_is_mock is not None and item.is_mock != expected_is_mock:
                raise ValueError("数据真实性标记与采集来源不一致，拒绝入库")
            key = ("url", str(item.source_url)) if item.source_url is not None else (
                "id", item.source_name, item.external_id,
            )
            if key in seen:
                result.duplicate_count += 1
                continue
            seen.add(key)
            normalized.append(item)
        except (ValidationError, TypeError, ValueError) as error:
            result.validation_failed_count += 1
            result.failed_count += 1
            result.errors.append(f"第 {position} 条内容清洗/校验失败：{_error_message(error)}")
            logger.warning(result.errors[-1])
    result.normalized_count = len(normalized)
    if not normalized:
        return result
    try:
        active_engine = engine if engine is not None else get_engine()
        init_db(active_engine)
    except (OSError, SQLAlchemyError, ValidationError) as error:
        result.write_failed_count = len(normalized)
        result.failed_count += len(normalized)
        result.errors.append(f"SQLite 初始化失败：{_error_message(error)}")
        logger.exception("SQLite 初始化失败")
        return result

    for item in normalized:
        try:
            values = item.model_dump(mode="python")
            values["source_url"] = str(item.source_url) if item.source_url is not None else None
            statement = insert(ContentRecord).values(**values).on_conflict_do_nothing()
            with get_session(active_engine) as session:
                inserted = session.execute(statement).rowcount
            if inserted:
                result.inserted_count += 1
            else:
                result.duplicate_count += 1
        except SQLAlchemyError as error:
            result.failed_count += 1
            result.write_failed_count += 1
            result.errors.append(f"内容 {item.external_id} 写入失败：{_error_message(error)}")
            logger.error("内容写入失败 external_id=%s", item.external_id)
    logger.info(
        "SQLite 内容入库 新增=%s 重复=%s 失败=%s",
        result.inserted_count, result.duplicate_count, result.failed_count,
    )
    return result


def save_news_items(items: list[ContentItem], engine: Engine | None = None) -> IngestionResult:
    """Backward-compatible entry point for the Steam and RSS collectors."""
    return save_content_items(items, engine=engine)


def load_analysis_items(*, include_mock: bool = False, engine: Engine | None = None) -> list[ContentItem]:
    """Exclude mocks in SQL by default, before any future real-world aggregation.

    include_mock=True is exclusively for explicitly labeled demonstrations; its
    synthetic interactions must never support real-world trend conclusions.
    """
    active_engine = engine if engine is not None else get_engine()
    init_db(active_engine)
    statement = select(ContentRecord).order_by(ContentRecord.published_at.desc(), ContentRecord.id)
    if not include_mock:
        statement = statement.where(ContentRecord.is_mock.is_(False))
    else:
        logger.warning("演示模式包含模拟数据；模拟互动量禁止用于真实热点趋势结论")
    with get_session(active_engine) as session:
        return [ContentItem.model_validate(row) for row in session.scalars(statement)]


def collect_and_store_steam_news(
    app_ids: list[int] | None = None, count: int = 10, *, engine: Engine | None = None
) -> list[SteamIngestionResult]:
    """Collect the five configured games by default, isolating request failures."""
    results = []
    for app_id in STEAM_GAMES if app_ids is None else app_ids:
        collection = fetch_steam_news(app_id, count=count)
        storage = save_news_items(collection.items, engine=engine)
        results.append(SteamIngestionResult(collection=collection, storage=storage))
    return results


class CollectionCounts(BaseModel):
    received_count: int = Field(default=0, ge=0)
    collected_count: int = Field(default=0, ge=0)
    normalized_count: int = Field(default=0, ge=0)
    inserted_count: int = Field(default=0, ge=0)
    duplicate_count: int = Field(default=0, ge=0)
    skipped_count: int = Field(default=0, ge=0)
    limited_count: int = Field(default=0, ge=0)
    validation_failed_count: int = Field(default=0, ge=0)
    write_failed_count: int = Field(default=0, ge=0)
    source_failure_count: int = Field(default=0, ge=0)

    @computed_field
    @property
    def failed_count(self) -> int:
        """Failed records only; unavailable sources have a separate counter."""
        return self.validation_failed_count + self.write_failed_count


class SourceCollectionReport(CollectionCounts):
    collector: Literal["steam", "rss", "mock"]
    source_name: str
    source_id: str
    is_mock: bool
    started_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    finished_at: AwareDatetime | None = None
    skipped: bool = False
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    sample_external_ids: list[str] = Field(default_factory=list)

    @computed_field
    @property
    def status(self) -> str:
        if self.skipped:
            return "skipped"
        if self.source_failure_count or self.failed_count:
            return "partial_failure" if self.inserted_count or self.duplicate_count else "failed"
        return "success"


def _sum_counts(sources: list[SourceCollectionReport]) -> CollectionCounts:
    return CollectionCounts(**{name: sum(getattr(source, name) for source in sources)
                               for name in CollectionCounts.model_fields})


class CollectionReport(BaseModel):
    task_id: str = Field(default_factory=lambda: str(uuid4()))
    collector: Literal["all", "steam", "rss", "mock"]
    started_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    finished_at: AwareDatetime | None = None
    sources: list[SourceCollectionReport] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    database_path: str | None = None
    report_path: str | None = None
    notice: str = "真实新闻条数不代表玩家讨论量；模拟互动数据禁止用于真实热点趋势结论。"

    @computed_field
    @property
    def real_data(self) -> CollectionCounts:
        return _sum_counts([source for source in self.sources if not source.is_mock])

    @computed_field
    @property
    def mock_data(self) -> CollectionCounts:
        return _sum_counts([source for source in self.sources if source.is_mock])

    @computed_field
    @property
    def totals(self) -> CollectionCounts:
        return _sum_counts(self.sources)

    @computed_field
    @property
    def duration_seconds(self) -> float:
        return max(0, (self.finished_at - self.started_at).total_seconds()) if self.finished_at else 0

    @computed_field
    @property
    def status(self) -> str:
        statuses = {source.status for source in self.sources}
        if self.errors or statuses & {"failed", "partial_failure"}:
            return "partial_failure" if statuses & {"success", "partial_failure"} else "failed"
        return "success" if "success" in statuses else "skipped"


class _CollectedBatch(BaseModel):
    items: list[Any] = Field(default_factory=list)
    received_count: int = 0
    validation_failed_count: int = 0
    duplicate_count: int = 0
    skipped_count: int = 0
    limited_count: int = 0
    source_failed: bool = False
    disabled: bool = False
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _run_source(
    report: CollectionReport, collector: Literal["steam", "rss", "mock"],
    source_name: str, source_id: str, is_mock: bool,
    fetch: Callable[[], _CollectedBatch], engine: Engine | None,
) -> None:
    source = SourceCollectionReport(collector=collector, source_name=source_name,
                                    source_id=source_id, is_mock=is_mock)
    report.sources.append(source)
    try:
        batch = fetch()
        source.received_count = batch.received_count
        source.collected_count = len(batch.items)
        source.validation_failed_count = batch.validation_failed_count
        source.duplicate_count = batch.duplicate_count
        source.skipped_count = batch.skipped_count
        source.limited_count = batch.limited_count
        source.source_failure_count = int(batch.source_failed)
        source.skipped = batch.disabled
        source.errors.extend(batch.errors)
        source.warnings.extend(batch.warnings)
        if source.skipped:
            return
        storage = save_content_items(batch.items, engine=engine, expected_is_mock=is_mock)
        source.normalized_count = storage.normalized_count
        source.inserted_count = storage.inserted_count
        source.duplicate_count += storage.duplicate_count
        source.validation_failed_count += storage.validation_failed_count
        source.write_failed_count = storage.write_failed_count
        source.errors.extend(storage.errors)
        source.sample_external_ids = [item.external_id for item in batch.items[:2]
                                      if isinstance(item, ContentItem)]
    except Exception as error:
        source.source_failure_count = 1
        source.errors.append(f"来源执行异常：{_error_message(error)}")
        logger.exception("采集来源执行异常 source=%s", source_id)
    finally:
        source.finished_at = datetime.now(UTC)
        logger.info("采集来源结束 source=%s status=%s collected=%s inserted=%s duplicates=%s failed_records=%s source_failed=%s",
                    source_id, source.status, source.collected_count, source.inserted_count,
                    source.duplicate_count, source.failed_count, source.source_failure_count)


def _steam_sources(report: CollectionReport, engine: Engine | None, app_ids, count) -> None:
    for app_id in STEAM_GAMES if app_ids is None else app_ids:
        def fetch(app_id=app_id):
            result = fetch_steam_news(app_id, count=count)
            return _CollectedBatch(items=result.items, received_count=result.received_count,
                validation_failed_count=result.failed_count, duplicate_count=result.duplicate_count,
                source_failed=result.request_failed, errors=result.errors)
        _run_source(report, "steam", STEAM_GAMES.get(app_id, f"Steam App {app_id}"),
                    f"steam:{app_id}", False, fetch, engine)


def _rss_sources(report: CollectionReport, engine: Engine | None, config_path, max_items) -> None:
    try:
        config = load_rss_sources(config_path)
    except Exception as error:
        def failed_config():
            return _CollectedBatch(source_failed=True, errors=[f"RSS 配置加载异常：{_error_message(error)}"])
        _run_source(report, "rss", "RSS 配置", "rss:configuration", False, failed_config, engine)
        return
    if config.errors or not config.sources:
        def configuration():
            return _CollectedBatch(source_failed=bool(config.errors), disabled=not bool(config.errors),
                errors=config.errors, warnings=[] if config.errors else ["RSS 来源配置为空，本次跳过；请添加已核验的订阅 URL。"])
        _run_source(report, "rss", "RSS 配置", "rss:configuration", False, configuration, engine)
    for rss_source in config.sources:
        def fetch(rss_source=rss_source):
            result = fetch_rss_news(rss_source, max_items=max_items)
            return _CollectedBatch(items=result.items, received_count=result.received_count,
                validation_failed_count=result.failed_count, duplicate_count=result.duplicate_count,
                skipped_count=result.skipped_count, limited_count=result.limited_count,
                source_failed=result.source_failed, disabled=result.disabled,
                errors=result.errors, warnings=result.warnings)
        _run_source(report, "rss", rss_source.name, f"rss:{rss_source.url}", False, fetch, engine)


def _mock_source(report: CollectionReport, engine: Engine | None, count, seed, reference_time) -> None:
    def fetch():
        items = generate_mock_discussions(count, seed=seed, reference_time=reference_time)
        return _CollectedBatch(items=items, received_count=len(items), warnings=[MOCK_NOTICE])
    _run_source(report, "mock", "模拟社区（合成数据）", "mock:community", True, fetch, engine)


def save_collection_report(report: CollectionReport, path: str | Path) -> Path:
    """Atomically export the Pydantic report; propagate errors to the task boundary."""
    target = Path(path).expanduser()
    target = (target if target.is_absolute() else PROJECT_ROOT / target).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    previous_path = report.report_path
    report.report_path = str(target)
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                                         prefix=".ingestion-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(report.model_dump_json(indent=2))
        temporary.replace(target)
    except Exception:
        report.report_path = previous_path
        raise
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return target


def _run_task(collector, runner: Callable[[CollectionReport], None], report_path,
              engine: Engine | None = None) -> CollectionReport:
    report = CollectionReport(collector=collector)
    try:
        report.database_path = str(engine.url.database) if engine is not None else str(get_settings().database_path)
    except (OSError, ValidationError):
        # Each source records configuration failures independently below.
        report.database_path = None
    logger.info("采集任务开始 task_id=%s collector=%s", report.task_id, collector)
    try:
        runner(report)
    except Exception as error:
        report.errors.append(f"任务执行异常：{_error_message(error)}")
        logger.exception("采集任务执行异常 task_id=%s", report.task_id)
    finally:
        report.finished_at = datetime.now(UTC)
    if report_path is not None:
        try:
            save_collection_report(report, report_path)
        except (OSError, ValueError) as error:
            report.errors.append(f"采集报告保存失败：{_error_message(error)}")
            logger.exception("采集报告保存失败 task_id=%s", report.task_id)
    logger.info("采集任务结束 task_id=%s status=%s", report.task_id, report.status)
    return report


def run_steam_collector(app_ids: list[int] | None = None, count: int = 10, *, engine: Engine | None = None,
                        report_path: str | Path | None = None) -> CollectionReport:
    return _run_task("steam", lambda report: _steam_sources(report, engine, app_ids, count), report_path, engine)


def run_rss_collector(config_path: str | Path | None = None, *, max_items: int | None = None,
                      engine: Engine | None = None, report_path: str | Path | None = None) -> CollectionReport:
    return _run_task("rss", lambda report: _rss_sources(report, engine, config_path, max_items), report_path, engine)


def run_mock_collector(count: int = 80, *, seed: int = 42, reference_time: datetime = DEFAULT_REFERENCE_TIME,
                       engine: Engine | None = None, report_path: str | Path | None = None) -> CollectionReport:
    return _run_task("mock", lambda report: _mock_source(report, engine, count, seed, reference_time), report_path, engine)


def run_all_collectors(*, steam_app_ids: list[int] | None = None, steam_count: int = 10,
                        rss_config_path: str | Path | None = None, rss_max_items: int | None = None,
                        mock_count: int = 80, mock_seed: int = 42,
                        mock_reference_time: datetime = DEFAULT_REFERENCE_TIME,
                        engine: Engine | None = None, report_path: str | Path | None = None) -> CollectionReport:
    def run(report):
        stages = [
            ("steam", lambda: _steam_sources(report, engine, steam_app_ids, steam_count)),
            ("rss", lambda: _rss_sources(report, engine, rss_config_path, rss_max_items)),
            ("mock", lambda: _mock_source(report, engine, mock_count, mock_seed, mock_reference_time)),
        ]
        for collector, stage in stages:
            try:
                stage()
            except Exception as error:
                message = f"采集阶段异常：{_error_message(error)}"
                _run_source(report, collector, f"{collector} 配置/执行", f"{collector}:stage", collector == "mock",
                            lambda message=message: _CollectedBatch(source_failed=True, errors=[message]), engine)
    return _run_task("all", run, report_path, engine)


def main() -> int:
    parser = argparse.ArgumentParser(description="统一采集 Steam、RSS 和模拟社区数据并输出真实/模拟分类报告")
    parser.add_argument("--source", choices=["all", "steam", "rss", "mock"], default="all")
    parser.add_argument("--app-id", type=int, action="append", help="可重复指定；默认采集五款游戏")
    parser.add_argument("--count", "--steam-count", type=int, default=10, help="每款游戏的 Steam 新闻条数")
    parser.add_argument("--rss-config", help="RSS 来源 YAML 文件")
    parser.add_argument("--rss-limit", type=int, help="每 RSS 来源的处理上限")
    parser.add_argument("--mock-count", type=int, default=80)
    parser.add_argument("--mock-seed", type=int, default=42)
    parser.add_argument("--mock-reference-time", type=datetime.fromisoformat, default=DEFAULT_REFERENCE_TIME)
    parser.add_argument("--report", help="JSON 报告输出路径，默认按任务 ID 保存到 data/reports/")
    arguments = parser.parse_args()
    try:
        logging.basicConfig(level=get_settings().log_level)
    except (OSError, ValidationError) as error:
        logging.basicConfig(level=logging.INFO)
        logger.error("配置校验失败，将在各来源报告中记录：%s", _error_message(error))
    if arguments.source == "steam":
        report = run_steam_collector(arguments.app_id, count=arguments.count)
    elif arguments.source == "rss":
        report = run_rss_collector(arguments.rss_config, max_items=arguments.rss_limit)
    elif arguments.source == "mock":
        report = run_mock_collector(arguments.mock_count, seed=arguments.mock_seed,
                                    reference_time=arguments.mock_reference_time)
    else:
        report = run_all_collectors(steam_app_ids=arguments.app_id, steam_count=arguments.count,
            rss_config_path=arguments.rss_config, rss_max_items=arguments.rss_limit,
            mock_count=arguments.mock_count, mock_seed=arguments.mock_seed,
            mock_reference_time=arguments.mock_reference_time)
    target = arguments.report or f"data/reports/ingestion_{report.task_id}.json"
    try:
        save_collection_report(report, target)
    except (OSError, ValueError) as error:
        report.errors.append(f"采集报告保存失败：{_error_message(error)}")
        logger.exception("采集报告保存失败")
    print(report.model_dump_json(indent=2))
    return int(report.status in {"failed", "partial_failure"})


if __name__ == "__main__":
    raise SystemExit(main())
