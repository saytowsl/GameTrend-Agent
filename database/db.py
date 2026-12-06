"""Lazy SQLite initialization and transaction-safe SQLAlchemy sessions."""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
import logging

from sqlalchemy import URL, create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from config import get_settings
from database.models import Base, ContentRecord

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Create the data directory only when the database is first used."""
    database_path = get_settings().database_path
    database_path.parent.mkdir(parents=True, exist_ok=True)
    return create_engine(
        URL.create("sqlite", database=str(database_path)),
        connect_args={"check_same_thread": False, "timeout": 10},
        pool_pre_ping=True,
    )


def init_db(engine: Engine | None = None) -> None:
    """Create missing tables without deleting or replacing existing data."""
    active_engine = engine if engine is not None else get_engine()
    Base.metadata.create_all(active_engine)
    # Additive compatibility with the day-one schema; never delete existing rows.
    with active_engine.begin() as connection:
        columns = {column["name"] for column in inspect(connection).get_columns("content_items")}
        additions = {
            "app_id": "INTEGER CHECK (app_id IS NULL OR app_id > 0)",
            "source_type": "VARCHAR(20) NOT NULL DEFAULT 'news' CHECK (source_type IN ('news', 'community'))",
            "like_count": "INTEGER CHECK (like_count IS NULL OR like_count >= 0)",
            "comment_count": "INTEGER CHECK (comment_count IS NULL OR comment_count >= 0)",
            "topic_category": "VARCHAR(50)",
            "sentiment": "VARCHAR(20) CHECK (sentiment IS NULL OR sentiment IN ('positive', 'neutral', 'negative'))",
        }
        for name, definition in additions.items():
            if name not in columns:
                # Identifiers and definitions are trusted constants, never user input.
                connection.execute(text(f"ALTER TABLE content_items ADD COLUMN {name} {definition}"))
                logger.info("Added %s to existing content_items table", name)
        for index in ContentRecord.__table__.indexes:
            index.create(bind=connection, checkfirst=True)
    logger.info("SQLite schema initialized: %s", active_engine.url)


@contextmanager
def get_session(engine: Engine | None = None) -> Iterator[Session]:
    """Commit on success and roll back and log failures."""
    active_engine = engine if engine is not None else get_engine()
    with Session(active_engine) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("Database transaction rolled back")
            raise


if __name__ == "__main__":
    logging.basicConfig(level=get_settings().log_level)
    try:
        init_db()
    except (OSError, SQLAlchemyError):
        logger.exception("SQLite initialization failed")
        raise SystemExit(1)
