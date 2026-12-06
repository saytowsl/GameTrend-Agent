"""Synthetic discussions only; no remote requests or production database writes."""

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta, timezone
import json
import random
import sys
from unittest.mock import Mock

from pydantic import ValidationError
import pytest
from sqlalchemy import URL, create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError

from collectors import mock_collector as mock
from database.db import get_session, init_db
from database.models import ContentRecord
from services import ingestion_service as ingestion
from utils.normalizer import ContentItem


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(URL.create("sqlite", database=str(tmp_path / "mock-test.db")))
    yield engine
    engine.dispose()


@pytest.mark.parametrize("count", [50, 51, 75, 80, 99, 100])
def test_count_game_topic_coverage_and_unique_comments(count):
    items = mock.generate_mock_discussions(count)
    assert len(items) == count
    assert len({item.content for item in items}) == count
    assert len({item.external_id for item in items}) == count
    games = Counter(item.game_name for item in items)
    assert set(games) == set(mock.GAMES)
    assert max(games.values()) - min(games.values()) <= 1
    for game in mock.GAMES:
        assert {item.topic_category for item in items if item.game_name == game} == set(mock.TOPIC_CATEGORIES)


def test_all_fields_are_explicitly_synthetic_and_valid():
    items = mock.generate_mock_discussions()
    assert len(items) == 80
    assert all(count == 16 for count in Counter(item.game_name for item in items).values())
    assert {item.sentiment for item in items} == set(mock.SENTIMENTS)
    for item in items:
        assert isinstance(item, ContentItem)
        assert item.is_mock is True and item.source_type == "community"
        assert item.source_name == mock.MOCK_SOURCE_NAME and item.source_url is None
        assert item.title.startswith("【模拟】") and item.content.startswith("【模拟讨论】")
        assert item.app_id == mock.GAMES[item.game_name]
        assert 0 <= item.like_count <= 1500 and 0 <= item.comment_count <= 200
        assert mock.DEFAULT_REFERENCE_TIME - timedelta(days=7) <= item.published_at < mock.DEFAULT_REFERENCE_TIME
        assert item.collected_at == mock.DEFAULT_REFERENCE_TIME


def test_complete_records_are_reproducible_and_count_extensions_preserve_prefix():
    first = mock.generate_mock_discussions(80, seed=42)
    second = mock.generate_mock_discussions(80, seed=42)
    larger = mock.generate_mock_discussions(100, seed=42)
    assert [item.model_dump(mode="json") for item in first] == [item.model_dump(mode="json") for item in second]
    assert first == larger[:80]


@pytest.mark.parametrize("seed", [0, -1, 2026])
def test_different_seeds_create_different_reproducible_records(seed):
    items = mock.generate_mock_discussions(seed=seed)
    assert items == mock.generate_mock_discussions(seed=seed)
    assert items != mock.generate_mock_discussions(seed=42)
    assert not ({item.external_id for item in items} & {
        item.external_id for item in mock.generate_mock_discussions(seed=42)
    })


def test_generator_does_not_mutate_global_random_state():
    previous = random.getstate()
    try:
        random.seed(123)
        state = random.getstate()
        mock.generate_mock_discussions()
        assert random.getstate() == state
    finally:
        random.setstate(previous)


def test_sentiment_text_changes_for_repeated_game_topic_pairs():
    grouped = defaultdict(list)
    for item in mock.generate_mock_discussions(100):
        grouped[item.game_name, item.topic_category].append(item)
    for items in grouped.values():
        assert len({item.sentiment for item in items}) == len(items)
        assert len({item.content for item in items}) == len(items)


def test_reference_time_is_normalized_to_utc_and_affects_record_identity():
    utc = mock.generate_mock_discussions()
    same_instant = mock.DEFAULT_REFERENCE_TIME.astimezone(timezone(timedelta(hours=8)))
    assert mock.generate_mock_discussions(reference_time=same_instant) == utc
    later = mock.generate_mock_discussions(reference_time=mock.DEFAULT_REFERENCE_TIME + timedelta(days=1))
    assert later[0].published_at - utc[0].published_at == timedelta(days=1)
    assert later[0].external_id != utc[0].external_id


@pytest.mark.parametrize("kwargs", [
    {"count": 49}, {"count": 101}, {"count": 0}, {"count": True},
    {"count": "80"}, {"count": 80.0}, {"seed": False}, {"seed": "42"},
    {"reference_time": datetime(2026, 12, 1)},
])
def test_invalid_generation_options_are_rejected(kwargs):
    with pytest.raises(ValidationError):
        mock.generate_mock_discussions(**kwargs)


@pytest.mark.parametrize("field,value", [
    ("like_count", -1), ("comment_count", -1), ("like_count", True),
    ("like_count", None), ("comment_count", None), ("topic_category", None),
    ("topic_category", "  "), ("sentiment", None), ("sentiment", "unknown"),
    ("game_name", None), ("source_type", "invalid"), ("is_mock", False),
    ("source_url", "https://example.test/pretend-real-source"),
])
def test_model_rejects_incomplete_or_mislabeled_mock_community_records(field, value):
    values = mock.generate_mock_discussions(50)[0].model_dump(mode="python")
    values[field] = value
    with pytest.raises(ValidationError):
        ContentItem.model_validate(values)


def test_sqlite_round_trip_and_idempotent_insertion(engine):
    items = mock.generate_mock_discussions(50)
    first = ingestion.save_content_items(items, engine)
    second = ingestion.save_content_items(items, engine)
    assert (first.inserted_count, first.failed_count) == (50, 0)
    assert (second.inserted_count, second.duplicate_count, second.failed_count) == (0, 50, 0)
    with get_session(engine) as session:
        stored = [ContentItem.model_validate(row) for row in session.scalars(
            select(ContentRecord).order_by(ContentRecord.external_id)
        )]
        assert stored == items


def real_news():
    return ContentItem(source_name="Unit-test real-news schema", external_id="unit-test-real-news",
                       source_url="https://example.test/unit-test/news", title="Offline news fixture",
                       published_at=mock.DEFAULT_REFERENCE_TIME)


def test_analysis_excludes_mock_interactions_by_default(engine, caplog):
    real = real_news()
    items = mock.generate_mock_discussions(50)
    assert ingestion.save_content_items([real] + items, engine).inserted_count == 51
    analysis = ingestion.load_analysis_items(engine=engine)
    assert analysis == [real]
    assert analysis[0].like_count is None and analysis[0].comment_count is None
    demo = ingestion.load_analysis_items(include_mock=True, engine=engine)
    assert len(demo) == 51 and sum(item.is_mock for item in demo) == 50
    assert "禁止用于真实热点趋势结论" in caplog.text


def test_mock_only_database_produces_no_real_analysis_items(engine):
    ingestion.save_content_items(mock.generate_mock_discussions(50), engine)
    assert ingestion.load_analysis_items(engine=engine) == []


def create_previous_schema(engine):
    with engine.begin() as connection:
        connection.execute(text("""
            CREATE TABLE content_items (
                id INTEGER PRIMARY KEY, source_name VARCHAR(100) NOT NULL,
                external_id VARCHAR(255) NOT NULL, source_url TEXT, title VARCHAR(500) NOT NULL,
                content TEXT NOT NULL, game_name VARCHAR(255), app_id INTEGER,
                published_at DATETIME NOT NULL, collected_at DATETIME NOT NULL,
                is_mock BOOLEAN NOT NULL, UNIQUE (source_name, external_id)
            )
        """))
        connection.execute(text("CREATE UNIQUE INDEX uq_content_source_url ON content_items (source_url)"))
        connection.execute(text("""
            INSERT INTO content_items VALUES (
                1, 'Steam', 'legacy-news', 'https://example.test/unit-test/legacy', 'Preserved news',
                'Existing content', 'CS2', 730, '2026-01-01 00:00:00.000000',
                '2026-01-01 00:00:00.000000', 0
            )
        """))


def test_previous_database_is_upgraded_without_reclassifying_real_data(engine):
    create_previous_schema(engine)
    init_db(engine)
    init_db(engine)
    columns = {column["name"] for column in inspect(engine).get_columns("content_items")}
    assert {"source_type", "like_count", "comment_count", "topic_category", "sentiment"} <= columns
    with get_session(engine) as session:
        old = ContentItem.model_validate(session.scalars(select(ContentRecord)).one())
        assert old.source_type == "news" and old.is_mock is False
        assert old.like_count is None and old.comment_count is None
        assert old.content == "Existing content" and old.source_url is not None
    assert ingestion.save_content_items(mock.generate_mock_discussions(50), engine).inserted_count == 50
    assert len(ingestion.load_analysis_items(engine=engine)) == 1


@pytest.mark.parametrize("field,value", [("like_count", -1), ("comment_count", -1),
                                         ("source_type", "invalid"), ("sentiment", "unknown")])
def test_upgraded_database_enforces_new_field_constraints(engine, field, value):
    create_previous_schema(engine)
    init_db(engine)
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(text(f"UPDATE content_items SET {field} = :value WHERE id = 1"), {"value": value})


def test_cli_saves_explicitly_mock_records_and_displays_ten_samples(monkeypatch, capsys):
    save = Mock(return_value=ingestion.IngestionResult(inserted_count=80))
    monkeypatch.setattr(ingestion, "save_content_items", save)
    monkeypatch.setattr(sys, "argv", ["mock_collector", "--count", "80", "--seed", "42"])
    assert mock.main() == 0
    output = json.loads(capsys.readouterr().out)
    assert output["generated_count"] == 80 and len(output["samples"]) == 10
    assert "合成值" in output["notice"]
    assert all(item["is_mock"] is True and item["source_type"] == "community" for item in output["samples"])
    assert len(save.call_args.args[0]) == 80


def test_invalid_cli_options_do_not_write_to_database(monkeypatch):
    save = Mock()
    monkeypatch.setattr(ingestion, "save_content_items", save)
    monkeypatch.setattr(sys, "argv", ["mock_collector", "--count", "49"])
    assert mock.main() == 1
    save.assert_not_called()
