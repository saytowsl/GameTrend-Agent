"""SQLite schema corresponding to utils.normalizer.ContentItem."""

from datetime import UTC, datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


class UTCDateTime(TypeDecorator):
    """Preserve aware UTC timestamps through SQLite's naive datetime storage."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Timestamps must include a timezone.")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=UTC) if value is not None else None


class Base(DeclarativeBase):
    """Base for all application database tables."""


class LLMCallRecord(Base):
    """Append-only metadata for explicit model attempts, including failures and blocks."""
    __tablename__ = "llm_call_audits"
    id: Mapped[int] = mapped_column(primary_key=True)
    task: Mapped[str] = mapped_column(String(50))
    game_name: Mapped[str] = mapped_column(String(255))
    is_mock: Mapped[bool] = mapped_column(Boolean, nullable=False)
    state_json: Mapped[str] = mapped_column(Text)
    generated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(UTC))


class ContentRecord(Base):
    """Persisted content; source and external ID identify a unique item."""

    __tablename__ = "content_items"
    __table_args__ = (
        UniqueConstraint("source_name", "external_id", name="uq_content_source_external"),
        Index("uq_content_source_url", "source_url", unique=True),
        CheckConstraint("app_id IS NULL OR app_id > 0", name="ck_content_app_id"),
        CheckConstraint("source_type IN ('news', 'community')", name="ck_content_source_type"),
        CheckConstraint("like_count IS NULL OR like_count >= 0", name="ck_content_like_count"),
        CheckConstraint("comment_count IS NULL OR comment_count >= 0", name="ck_content_comment_count"),
        CheckConstraint("sentiment IS NULL OR sentiment IN ('positive', 'neutral', 'negative')",
                        name="ck_content_sentiment"),
        CheckConstraint("length(trim(source_name)) > 0", name="ck_content_source_name"),
        CheckConstraint("length(trim(external_id)) > 0", name="ck_content_external_id"),
        CheckConstraint("length(trim(title)) > 0", name="ck_content_title"),
        CheckConstraint(
            "is_mock = 1 OR (source_url IS NOT NULL AND length(trim(source_url)) > 0)",
            name="ck_content_real_source_url",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source_name: Mapped[str] = mapped_column(String(100))
    external_id: Mapped[str] = mapped_column(String(255))
    source_url: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(String(500))
    content: Mapped[str] = mapped_column(Text, default="")
    game_name: Mapped[str | None] = mapped_column(String(255))
    app_id: Mapped[int | None] = mapped_column()
    source_type: Mapped[str] = mapped_column(String(20), default="news", server_default="news")
    like_count: Mapped[int | None] = mapped_column()
    comment_count: Mapped[int | None] = mapped_column()
    topic_category: Mapped[str | None] = mapped_column(String(50))
    sentiment: Mapped[str | None] = mapped_column(String(20))
    published_at: Mapped[datetime] = mapped_column(UTCDateTime())
    collected_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(UTC))
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
