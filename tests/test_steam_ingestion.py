"""Offline temporary-database tests; all records here are synthetic fixtures."""

from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from sqlalchemy import URL, create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError

from collectors.steam_collector import STEAM_GAMES, SteamFetchResult
from database.db import get_session, init_db
from database.models import ContentRecord
from services import ingestion_service as ingestion
from utils.normalizer import ContentItem


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(URL.create("sqlite", database=str(tmp_path / "steam-test.db")))
    yield engine
    engine.dispose()


def item(**changes):
    return ContentItem(**({
        "source_name": "Steam", "external_id": "730:unit-test-1",
        "source_url": "https://example.com/unit-test/news-1", "title": "Synthetic test record",
        "content": "Not live Steam data", "game_name": "CS2", "app_id": 730,
        "published_at": datetime(2026, 1, 1, tzinfo=UTC), "is_mock": False,
    } | changes))


def test_news_is_stored_with_app_id_source_and_utc_time(engine):
    result = ingestion.save_news_items([item()], engine)
    assert (result.inserted_count, result.duplicate_count, result.failed_count) == (1, 0, 0)
    with get_session(engine) as session:
        saved = ContentItem.model_validate(session.scalars(select(ContentRecord)).one())
        assert saved == item().model_copy(update={"collected_at": saved.collected_at})


def test_source_url_deduplication_survives_separate_runs(engine):
    first = ingestion.save_news_items([item(), item(external_id="730:unit-test-2")], engine)
    second = ingestion.save_news_items([item()], engine)
    assert (first.inserted_count, first.duplicate_count) == (1, 1)
    assert (second.inserted_count, second.duplicate_count) == (0, 1)
    with get_session(engine) as session:
        assert len(session.scalars(select(ContentRecord)).all()) == 1
    assert any(index["name"] == "uq_content_source_url" and index["unique"]
               for index in inspect(engine).get_indexes("content_items"))


def test_source_external_id_deduplication_is_preserved(engine):
    result = ingestion.save_news_items([
        item(), item(source_url="https://example.com/unit-test/another-url"),
    ], engine)
    assert (result.inserted_count, result.duplicate_count) == (1, 1)


def test_database_initialization_failure_is_reported(engine, monkeypatch):
    monkeypatch.setattr(ingestion, "init_db", Mock(side_effect=IntegrityError(
        "synthetic initialization failure", None, Exception("unit test"),
    )))
    result = ingestion.save_news_items([item()], engine)
    assert result.inserted_count == 0 and result.failed_count == 1
    assert "初始化失败" in result.errors[0]


def test_one_failed_game_does_not_block_other_games(engine, monkeypatch):
    def fetch(app_id, count):
        if app_id == 730:
            return SteamFetchResult(app_id=730, game_name="CS2", request_failed=True,
                                    errors=["Synthetic offline failure"])
        return SteamFetchResult(app_id=570, game_name="Dota 2", received_count=1,
                                items=[item(app_id=570, game_name="Dota 2")])
    mock_fetch = Mock(side_effect=fetch)
    monkeypatch.setattr(ingestion, "fetch_steam_news", mock_fetch)
    results = ingestion.collect_and_store_steam_news([730, 570], engine=engine)
    assert results[0].collection.request_failed
    assert results[1].storage.inserted_count == 1
    assert mock_fetch.call_count == 2


def test_default_pipeline_requests_ten_news_items_for_all_five_games(monkeypatch):
    fetch = Mock(side_effect=lambda app_id, count: SteamFetchResult(app_id=app_id))
    monkeypatch.setattr(ingestion, "fetch_steam_news", fetch)
    results = ingestion.collect_and_store_steam_news()
    assert len(results) == 5
    assert [call.args[0] for call in fetch.call_args_list] == list(STEAM_GAMES)
    assert all(call.kwargs["count"] == 10 for call in fetch.call_args_list)


def create_legacy_schema(engine, *, duplicate_url=False):
    with engine.begin() as connection:
        connection.execute(text("""
            CREATE TABLE content_items (
                id INTEGER PRIMARY KEY, source_name VARCHAR(100) NOT NULL,
                external_id VARCHAR(255) NOT NULL, source_url TEXT, title VARCHAR(500) NOT NULL,
                content TEXT NOT NULL, game_name VARCHAR(255), published_at DATETIME NOT NULL,
                collected_at DATETIME NOT NULL, is_mock BOOLEAN NOT NULL
            )
        """))
        for position in range(2 if duplicate_url else 1):
            connection.execute(text("""
                INSERT INTO content_items
                (source_name, external_id, source_url, title, content, game_name,
                 published_at, collected_at, is_mock)
                VALUES ('Steam', :gid, 'https://example.com/unit-test/legacy', 'Legacy test',
                        '', 'CS2', '2026-01-01 00:00:00.000000', '2026-01-01 00:00:00.000000', 0)
            """), {"gid": f"legacy-{position}"})


def test_legacy_database_gets_additive_migration_without_data_loss(engine):
    create_legacy_schema(engine)
    init_db(engine)
    init_db(engine)
    assert "app_id" in {column["name"] for column in inspect(engine).get_columns("content_items")}
    with get_session(engine) as session:
        saved = session.scalars(select(ContentRecord)).one()
        assert saved.external_id == "legacy-0" and saved.app_id is None
    assert ingestion.save_news_items([item()], engine).inserted_count == 1


def test_legacy_duplicate_urls_are_reported_without_deleting_data(engine):
    create_legacy_schema(engine, duplicate_url=True)
    result = ingestion.save_news_items([item()], engine)
    assert result.failed_count == 1 and "初始化失败" in result.errors[0]
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM content_items")).scalar_one() == 2
