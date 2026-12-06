"""Test schema creation and transactions against temporary SQLite files."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import URL, create_engine, inspect, select
from sqlalchemy.exc import IntegrityError

from database.db import get_session, init_db
from database.models import ContentRecord
from utils.normalizer import ContentItem


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(URL.create("sqlite", database=str(tmp_path / "test.db")))
    init_db(engine)
    yield engine
    engine.dispose()


def record(**overrides):
    values = dict(source_name="Steam", external_id="test-news-1", title="Test update",
                  source_url="https://store.steampowered.com/news/",
                  published_at=datetime.now(UTC), is_mock=False)
    return ContentRecord(**(values | overrides))


def test_init_db_is_idempotent_and_preserves_rows(engine):
    with get_session(engine) as session:
        session.add(record())
    init_db(engine)
    assert "content_items" in inspect(engine).get_table_names()
    with get_session(engine) as session:
        saved = session.scalars(select(ContentRecord)).one()
        item = ContentItem.model_validate(saved)
        assert item.external_id == "test-news-1"
        assert item.published_at.utcoffset().total_seconds() == 0
        assert item.is_mock is False


def test_database_rejects_missing_real_source(engine):
    with pytest.raises(IntegrityError):
        with get_session(engine) as session:
            session.add(record(source_url=None))
    with get_session(engine) as session:
        assert session.scalars(select(ContentRecord)).all() == []
        session.add(record(source_name="mock", source_url=None, is_mock=True))
    with get_session(engine) as session:
        assert session.scalars(select(ContentRecord)).one().is_mock is True


def test_duplicate_source_is_rejected_without_losing_existing_data(engine):
    with get_session(engine) as session:
        session.add(record())
    with pytest.raises(IntegrityError):
        with get_session(engine) as session:
            session.add(record())
    with get_session(engine) as session:
        assert len(session.scalars(select(ContentRecord)).all()) == 1


def test_session_rolls_back_application_errors(engine):
    with pytest.raises(RuntimeError, match="abort"):
        with get_session(engine) as session:
            session.add(record())
            session.flush()
            raise RuntimeError("abort")
    with get_session(engine) as session:
        assert session.scalars(select(ContentRecord)).all() == []
