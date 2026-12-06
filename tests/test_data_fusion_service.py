"""Fusion preserves stored data and treats fuzzy matches as review hints."""

from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
import sqlite3

import pytest
from sqlalchemy import URL, create_engine, select, text

from config import PROJECT_ROOT, Settings
from database.db import get_session, init_db
from database.models import ContentRecord
from services.data_fusion_service import (
    FusionQuery,
    fuse_content_items,
    query_fused_data,
)
from utils.normalizer import ContentItem


@pytest.fixture
def engine(tmp_path):
    active = create_engine(URL.create("sqlite", database=str(tmp_path / "fusion-test.db")))
    init_db(active)
    yield active
    active.dispose()


def news(*, source="Steam", url="https://example.test/patch-1", game="CS2",
         published=datetime(2026, 6, 1, tzinfo=UTC), title="Version 2.0 update",
         content=None, external_id=None):
    body = content or (
        "The developers shared a detailed update covering matchmaking, map changes, and "
        "several balance adjustments for this release. The full notes explain the affected "
        "systems and planned rollout schedule for players across all regions."
    )
    return ContentItem(
        source_name=source,
        external_id=external_id or f"{source}-{url.rsplit('/', 1)[-1]}",
        source_url=url,
        title=title,
        content=body,
        game_name=game,
        app_id=730 if game == "CS2" else 570,
        published_at=published,
        collected_at=published + timedelta(hours=1),
        is_mock=False,
    )


def mock_item(*, title="[模拟讨论] 版本更新建议", content="模拟玩家建议内容，不代表真实社区观点。",
              external_id="mock-1"):
    return ContentItem(
        source_name="模拟社区（合成数据）",
        external_id=external_id,
        source_url=None,
        title=title,
        content=content,
        game_name="CS2",
        app_id=730,
        source_type="community",
        like_count=12,
        comment_count=3,
        topic_category="玩家建议",
        sentiment="neutral",
        published_at=datetime(2026, 6, 1, tzinfo=UTC),
        collected_at=datetime(2026, 6, 1, 1, tzinfo=UTC),
        is_mock=True,
    )


def record(item):
    values = item.model_dump(mode="python")
    values["source_url"] = str(item.source_url) if item.source_url else None
    return ContentRecord(**values)


def test_normalizes_text_and_converts_aware_timestamps_to_utc():
    item = news().model_dump(mode="python")
    item["title"] = "  Cafe\u0301 <b>Patch</b>  "
    item["content"] = "<p>  Update&nbsp; notes </p><script>hidden()</script>"
    item["published_at"] = "2026-06-01T08:00:00+08:00"
    item["collected_at"] = datetime(2026, 6, 1, 9, tzinfo=UTC)

    result = fuse_content_items([item])

    assert result.status == "success"
    assert result.items[0].title == "Café Patch"
    assert result.items[0].content == "Update notes"
    assert result.items[0].published_at.tzinfo == UTC
    assert result.items[0].published_at.hour == 0
    assert result.items[0].is_mock is False


def test_url_duplicate_is_collapsed_in_view_but_attributions_are_preserved():
    first = news(source="Steam", url="https://example.test/shared")
    second = news(source="RSS Mirror", url="https://example.test/shared", external_id="rss-1")

    result = fuse_content_items([first, second])

    assert len(result.records) == 2
    assert len(result.items) == 1
    assert result.duplicate_count == 1
    assert result.duplicates[0].method == "source_url"
    assert {record.item.source_name for record in result.records} == {"Steam", "RSS Mirror"}


def test_no_url_fuzzy_match_is_review_candidate_and_never_deletes_record():
    body = "Detailed player discussion " + ("about the current update and its effects. " * 5)
    first = mock_item(title="[模拟讨论] 版本更新建议", content=body, external_id="mock-a")
    second = mock_item(title="模拟讨论 版本更新建议", content=body, external_id="mock-b")

    result = fuse_content_items([first, second])

    assert len(result.records) == len(result.items) == 2
    assert result.duplicates[0].method == "title_content"
    assert result.duplicates[0].decision == "candidate"
    assert all(item.is_mock for item in result.items)


def test_same_title_with_different_body_is_not_a_duplicate_or_event():
    first = news(title="Version 2.0 update", content="Details about matchmaking. " * 10)
    second = news(source="RSS", url="https://example.test/second",
                  title="Version 2.0 update", content="Details about farming crops. " * 10,
                  external_id="rss-2")

    result = fuse_content_items([first, second])

    assert len(result.items) == 2
    assert result.duplicates == []
    assert result.event_links == []


def test_cross_source_event_is_only_a_candidate_and_never_changes_item_counts():
    first = news(source="Steam", url="https://example.test/steam")
    second = news(source="Gaming RSS", url="https://example.test/rss",
                  title="Version 2.0 update news", external_id="rss-3",
                  published=first.published_at + timedelta(hours=4))

    result = fuse_content_items([first, second])

    assert len(result.items) == 2
    assert len(result.event_links) == 1
    assert result.event_links[0].status == "candidate"
    assert result.event_links[0].is_mock is False
    assert "within_48_hours" in result.event_links[0].evidence


def test_requires_explicit_mock_flag_and_aware_timestamps():
    raw = news().model_dump(mode="python")
    del raw["is_mock"]
    result = fuse_content_items([raw])
    assert result.records == []
    assert result.issues[0].code == "invalid_record"

    raw = news().model_dump(mode="python")
    raw["published_at"] = datetime(2026, 6, 1)
    result = fuse_content_items([raw])
    assert result.records == []
    assert result.issues[0].code == "invalid_record"


def test_sqlite_query_filters_by_game_source_time_and_mock_scope(engine):
    steam = news(source="Steam", url="https://example.test/steam", published=datetime(2026, 6, 1, tzinfo=UTC))
    rss = news(source="Gaming RSS", url="https://example.test/rss", external_id="rss-1",
               published=datetime(2026, 6, 2, tzinfo=UTC))
    other_game = news(source="Steam", url="https://example.test/dota", external_id="steam-dota",
                      game="Dota 2", published=datetime(2026, 6, 2, tzinfo=UTC))
    mock = mock_item()
    with get_session(engine) as session:
        for item in (steam, rss, other_game, mock):
            session.add(record(item))

    all_real = query_fused_data(engine=engine)
    assert all_real.status == "success"
    assert all(item.is_mock is False for item in all_real.items)
    assert {item.source_name for item in all_real.items} == {"Steam", "Gaming RSS"}
    assert len(all_real.items) == 3

    community = query_fused_data({"data_scope": "all", "source_type": "community"}, engine=engine)
    assert len(community.items) == 1 and community.items[0].is_mock is True

    multiple_sources = query_fused_data({"source_names": ["Steam", "Gaming RSS"]}, engine=engine)
    assert len(multiple_sources.items) == 3

    filtered = query_fused_data(FusionQuery(
        game_name="CS2",
        source_names=["Gaming RSS"],
        published_from=datetime(2026, 6, 2, tzinfo=UTC),
        published_to=datetime(2026, 6, 2, 23, 59, tzinfo=UTC),
    ), engine=engine)
    assert len(filtered.items) == 1
    assert filtered.items[0].source_name == "Gaming RSS"
    assert filtered.items[0].game_name == "CS2"

    mocks = query_fused_data({"data_scope": "mock"}, engine=engine)
    assert len(mocks.items) == 1
    assert mocks.items[0].is_mock is True
    assert mocks.mock_items == mocks.items


def test_query_limit_reports_truncation_and_invalid_query_is_readable(engine):
    with get_session(engine) as session:
        for index in range(3):
            item = news(url=f"https://example.test/{index}", external_id=f"steam-{index}")
            session.add(record(item))

    result = query_fused_data({"limit": 2}, engine=engine)
    assert len(result.items) == 2
    assert result.matched_count == 3
    assert result.truncated is True

    invalid = query_fused_data({"published_from": "2026-06-01T00:00:00"}, engine=engine)
    assert invalid.status == "failed"
    assert invalid.issues[0].code == "invalid_query"


def test_read_only_fusion_does_not_change_database_rows(engine):
    with get_session(engine) as session:
        session.add(record(news()))
    with get_session(engine) as session:
        before = len(session.scalars(select(ContentRecord.id)).all())

    query_fused_data(engine=engine)

    with get_session(engine) as session:
        after = len(session.scalars(select(ContentRecord.id)).all())
    assert before == after == 1


@pytest.mark.parametrize("overrides", [
    {"is_mock": "false"}, {"is_mock": 0}, {"is_mock": None},
    {"source_url": None}, {"title": "<b> </b>"}, {"source_name": " "},
    {"published_at": None}, {"collected_at": None},
])
def test_invalid_payload_is_logged_and_does_not_prevent_other_records(overrides, caplog):
    raw = news().model_dump(mode="python") | overrides
    result = fuse_content_items([raw, news()])
    assert result.status == "partial_failure"
    assert len(result.items) == 1
    assert result.records[0].index == 1
    assert "invalid_record" in caplog.text


def test_nullable_body_game_and_blank_url_keep_model_constraints():
    raw = news().model_dump(mode="python") | {"content": None, "game_name": " "}
    result = fuse_content_items([raw])
    assert result.status == "success"
    assert result.items[0].content == "" and result.items[0].game_name is None
    mock = mock_item().model_dump(mode="python") | {"source_url": " "}
    assert fuse_content_items([mock]).items[0].source_url is None


@pytest.mark.parametrize("change", [
    {"game_name": "Dota 2", "app_id": 570},
    {"published_at": datetime(2026, 6, 4, tzinfo=UTC)},
    {"title": "Version 3.0 update"},
    {"content": "Entirely different report concerning a tournament venue and ticketing. " * 5},
    {"game_name": None},
])
def test_event_links_reject_conflicting_game_time_version_or_body(change):
    a = news()
    b = news(source="RSS", url="https://example.test/other").model_copy(update=change)
    result = fuse_content_items([a, b])
    assert result.status == "success"
    assert result.event_links == []
    assert len(result.items) == 2


def test_separates_real_mock_and_content_types_even_for_same_url():
    a = news()
    # This is a synthetic news fixture, not a mock community row claiming an actual URL.
    b = a.model_copy(update={"is_mock": True})
    c = a.model_copy(update={"source_type": "community", "source_name": "Community fixture"})
    result = fuse_content_items([a, b, c])
    assert len(result.items) == 3 and result.duplicate_count == 0
    assert all(link.is_mock is False for link in result.event_links)
    assert len(result.real_items) == 2 and len(result.mock_items) == 1


def test_full_url_parameters_and_fragments_are_not_stripped():
    result = fuse_content_items([
        news(url="https://example.test/article?id=1#first"),
        news(url="https://example.test/article?id=2#first"),
        news(url="https://example.test/article?id=1#second"),
    ])
    assert len(result.items) == 3 and result.duplicates == []


def test_no_url_candidates_do_not_cross_sources_or_match_empty_short_bodies():
    a = mock_item()
    b = a.model_copy(update={"source_name": "Other mock community", "external_id": "other"})
    assert fuse_content_items([a, b]).duplicates == []
    c = a.model_copy(update={"external_id": "short"})
    assert fuse_content_items([a, c]).duplicates == []


def test_empty_database_and_invalid_query_failures_are_explicit(engine, caplog):
    assert query_fused_data(engine=engine).items == []
    for query in ({"limit": True}, {"source_names": [" "]}, {"data_scope": "invalid"},
                  {"published_from": "2026-06-02T00:00:00Z", "published_to": "2026-06-01T00:00:00Z"}, []):
        result = query_fused_data(query, engine=engine)
        assert result.status == "failed" and result.issues[0].code == "invalid_query"
    assert "invalid_query" in caplog.text


def test_database_error_is_logged_without_secret_and_does_not_initialize_schema(tmp_path, caplog):
    active = create_engine(URL.create("sqlite", database=str(tmp_path / "no-schema.db")))
    try:
        result = query_fused_data(engine=active)
        assert result.status == "failed" and result.issues[0].code == "database_error"
        with active.connect() as connection:
            assert connection.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).all() == []
        assert "database_error" in caplog.text
    finally:
        active.dispose()


def test_stored_invalid_mock_flags_are_not_coerced_into_real_data(engine):
    with get_session(engine) as session:
        session.add(record(news()))
    with engine.begin() as connection:
        connection.execute(text("UPDATE content_items SET is_mock=2"))
    result = query_fused_data({"data_scope": "all"}, engine=engine)
    assert result.items == [] and result.issues[0].code == "invalid_record"


def test_missing_default_database_is_not_created(tmp_path, monkeypatch, caplog):
    from services import data_fusion_service as service

    missing = tmp_path / "uninitialized.db"
    monkeypatch.setattr(service, "get_settings", lambda: Settings(database_path=missing))
    result = query_fused_data()
    assert result.status == "failed" and result.issues[0].code == "database_error"
    assert not missing.exists() and "database_error" in caplog.text


def test_invalid_values_and_database_errors_do_not_echo_credentials(caplog, monkeypatch):
    from services import data_fusion_service as service

    secret = "sensitive-fixture-do-not-display"
    raw = news().model_dump(mode="python") | {"published_at": secret}
    first = fuse_content_items([raw])
    def fail():
        raise RuntimeError(secret)
    monkeypatch.setattr(service, "get_engine", fail)
    monkeypatch.setattr(service, "get_settings", lambda: Settings(database_path=PROJECT_ROOT / "README.md"))
    second = query_fused_data()
    assert first.status == second.status == "failed"
    assert secret not in first.model_dump_json() + second.model_dump_json() + caplog.text


def test_url_deduplication_preserves_conflicting_games():
    a = news()
    b = a.model_copy(update={"game_name": "Dota 2", "app_id": 570})
    result = fuse_content_items([a, b])
    assert len(result.items) == 2 and result.duplicates == []


def test_real_community_can_link_to_news_without_becoming_news_or_mock():
    a = news()
    b = ContentItem.model_validate(a.model_dump(mode="python") | {
        "source_name": "Community fixture", "source_type": "community",
        "source_url": "https://example.test/community",
    })
    result = fuse_content_items([a, b])
    assert len(result.event_links) == 1 and len(result.items) == 2
    assert result.items[1].source_type == "community" and result.items[1].is_mock is False


def test_time_filter_is_inclusive_with_legacy_fractional_precision(engine):
    instant = datetime(2026, 6, 1, tzinfo=UTC)
    with get_session(engine) as session:
        session.add(record(news(published=instant)))
        session.add(record(news(url="https://example.test/micro", published=instant + timedelta(microseconds=1))))
    with engine.begin() as connection:
        connection.execute(text("UPDATE content_items SET published_at='2026-06-01 00:00:00' WHERE id=1"))
    result = query_fused_data({"published_from": instant.astimezone(timezone(timedelta(hours=8))),
                               "published_to": instant}, engine=engine)
    assert result.status == "success" and len(result.items) == 1
    assert result.records[0].database_id == 1


def test_current_sqlite_snapshot_preserves_sources_mock_flags_and_filters(tmp_path):
    """Use a snapshot of actual existing records, never write synthetic rows to the business DB."""
    path = PROJECT_ROOT / "data" / "gametrend.db"
    if not path.exists():
        pytest.skip("Existing local business database is not distributed with the project")
    before = sha256(path.read_bytes()).hexdigest()
    snapshot = tmp_path / "existing-snapshot.db"
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as source, sqlite3.connect(snapshot) as dest:
        source.backup(dest)
    active = create_engine(URL.create("sqlite", database=str(snapshot)))
    try:
        all_data = query_fused_data({"data_scope": "all", "limit": 2000}, engine=active)
        assert all_data.status == "success" and not all_data.truncated
        with active.connect() as connection:
            expected = connection.execute(text(
                "SELECT id, game_name, source_name, is_mock FROM content_items"
            )).all()
        assert len(all_data.records) == len(expected)
        by_id = {row.database_id: row.item for row in all_data.records}
        for row in expected:
            assert by_id[row.id].is_mock is bool(row.is_mock)
            assert by_id[row.id].source_name == row.source_name
        real = query_fused_data(engine=active)
        assert all(not item.is_mock for item in real.items)
        assert len(real.records) == sum(not row.is_mock for row in expected)
        for game in {row.game_name for row in expected if row.game_name}:
            scoped = query_fused_data({"data_scope": "all", "game_name": game}, engine=active)
            assert len(scoped.records) == sum(row.game_name == game for row in expected)
        if all_data.records:
            target = all_data.records[0].item
            scoped = query_fused_data({"data_scope": "all", "source_names": [target.source_name],
                                       "published_from": target.published_at,
                                       "published_to": target.published_at}, engine=active)
            assert scoped.records and all(item.published_at == target.published_at for item in scoped.items)
        repeated = fuse_content_items(all_data.items + all_data.items)
        assert repeated.duplicate_count >= len({str(item.source_url) for item in all_data.items if item.source_url})
        expected_mock_flags = {(row.item.source_name, row.item.external_id): row.item.is_mock
                               for row in all_data.records}
        assert all(row.item.is_mock is expected_mock_flags[(row.item.source_name, row.item.external_id)]
                   for row in repeated.records)
        assert sha256(path.read_bytes()).hexdigest() == before
    finally:
        active.dispose()
