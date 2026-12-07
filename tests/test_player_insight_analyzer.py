"""Offline player-insight contract tests; model payloads below are test fixtures only."""

from collections import Counter
from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

from openai import APIConnectionError, APIStatusError, APITimeoutError
from pydantic import ValidationError
import pytest

from analyzers.player_insight_analyzer import (
    InputComment,
    analyze_player_comments,
    comment_id,
    validate_player_insight_output,
)
from collectors.mock_collector import generate_mock_discussions
from config import Settings
from utils import llm_client
from utils.normalizer import ContentItem


def comment(key, text, *, is_mock=False, game="CS2", source="Test community", published=None):
    return ContentItem(
        source_name="模拟社区（合成数据）" if is_mock else source,
        external_id=key,
        source_url=None if is_mock else f"https://{key}.example.test/comment/{key}",
        title=f"【模拟讨论】{text[:24]}" if is_mock else f"Community feedback: {text[:24]}",
        content=text,
        game_name=game,
        app_id=730 if game == "CS2" else 570,
        source_type="community",
        like_count=4 if is_mock else None,
        comment_count=2 if is_mock else None,
        topic_category="玩家建议" if is_mock else None,
        sentiment="neutral" if is_mock else None,
        published_at=published or datetime(2026, 12, 1, tzinfo=UTC),
        collected_at=datetime(2026, 12, 2, tzinfo=UTC),
        is_mock=is_mock,
    )


def inputs(rows):
    return [InputComment(comment_id=comment_id(row), original=row, submitted_text=row.content[:2000],
                         truncated=len(row.content) > 2000)
            for row in rows]


def payload(rows, sentiments=None, **changes):
    rows = inputs(rows)
    labels = sentiments or ["neutral"] * len(rows)
    counts = Counter(labels)
    evidence = [{"comment_id": row.comment_id, "quote": row.submitted_text[:min(60, len(row.submitted_text))],
                 "sentiment": label} for row, label in zip(rows, labels, strict=True)]
    finding = lambda text, ids: {"text": "输入评论提到：" + text, "comment_ids": ids}
    return {
        "game_name": rows[0].original.game_name,
        "main_topics": [finding("对游戏体验的反馈", [row.comment_id for row in rows])],
        "player_needs": [finding("希望改进体验", [row.comment_id for row in rows if "希望" in row.submitted_text])]
                        if any("希望" in row.submitted_text for row in rows) else [],
        "pain_points": [finding("等待时间较长", [row.comment_id for row in rows if "匹配等待" in row.submitted_text])]
                        if any("匹配等待" in row.submitted_text for row in rows) else [],
        "sentiment": {name: counts[name] for name in ("positive", "neutral", "negative")},
        "feature_requests": [finding("增加匹配状态说明", [row.comment_id for row in rows
                                                         if "增加状态说明" in row.submitted_text])]
                            if any("增加状态说明" in row.submitted_text for row in rows) else [],
        "frequent_questions": [finding("匹配时间是否会缩短", [row.comment_id for row in rows])]
                              if len({row.submitted_text for row in rows}) >= 2 else [],
        "evidence": evidence,
        "confidence": 0.4,
        "version_feedback": [],
        "activity_feedback": [],
        "potential_needs": [{"text": "可能：玩家需要更明确的匹配进度", "comment_ids": [rows[0].comment_id]}]
                           if "匹配等待" in rows[0].submitted_text else [],
        "is_mock_analysis": rows[0].original.is_mock,
    } | changes


@pytest.fixture
def sdk(monkeypatch):
    llm_client.close_llm_clients()
    settings = Settings(enable_llm=True, llm_api_key="test-secret-not-real",
                        llm_base_url="https://example.test/v1", llm_model="test-model",
                        llm_max_retries=0)
    monkeypatch.setattr("analyzers.player_insight_analyzer.get_settings", lambda: settings)
    factory = MagicMock()
    client = MagicMock()
    factory.return_value = client
    monkeypatch.setattr(llm_client, "OpenAI", factory)
    yield factory, client
    llm_client.close_llm_clients()


def api_reply(result):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content=json.dumps(result, ensure_ascii=False), refusal=None), finish_reason="stop")])


@pytest.mark.parametrize(("labels", "expected"), [
    (["positive"], {"positive": 1, "neutral": 0, "negative": 0}),
    (["negative"], {"positive": 0, "neutral": 0, "negative": 1}),
    (["neutral"], {"positive": 0, "neutral": 1, "negative": 0}),
])
def test_structured_sentiment_is_tied_to_each_exact_comment(sdk, labels, expected):
    texts = {"positive": "版本更新后流畅多了，我很满意，希望保持这种体验。",
             "negative": "匹配等待时间太长，希望增加状态说明。",
             "neutral": "活动页面显示今晚八点开始，希望提供准确的时间说明。"}
    rows = [comment("one", texts[labels[0]], published=datetime(2026, 12, 1, tzinfo=UTC))]
    sdk[1].chat.completions.create.return_value = api_reply(payload(rows, labels))

    result = analyze_player_comments(rows)

    assert result.status == "success" and result.eligible_for_real_analysis
    assert result.analysis.sentiment.model_dump() == expected
    assert result.analysis.evidence[0].quote in rows[0].content
    assert result.input_comments[0].original == rows[0]
    assert result.analysis.player_needs[0].comment_ids == [result.input_comments[0].comment_id]
    assert sdk[0].call_count == 1
    sdk[1].chat.completions.create.assert_called_once()


def test_multiple_comments_can_support_same_issue_but_not_player_counts(sdk):
    rows = [comment(str(i), "匹配等待时间太长，建议增加状态说明。" + suffix,
                    published=datetime(2026, 12, i + 1, tzinfo=UTC))
            for i, suffix in enumerate(("请改进。", "希望尽快处理。"))]
    sdk[1].chat.completions.create.return_value = api_reply(payload(rows, ["negative", "negative"]))

    result = analyze_player_comments(rows)

    finding = result.analysis.frequent_questions[0]
    assert finding.support_count == 2
    assert set(finding.comment_ids) == {row.comment_id for row in result.input_comments}
    assert result.analysis.sentiment.negative == 2
    assert "评论条数不是独立玩家人数" in result.notice


def test_empty_input_and_no_real_stored_comments_are_insufficient_without_llm(sdk):
    result = analyze_player_comments([])
    assert result.status == "insufficient_data"
    assert "数据不足" in result.errors[0]
    sdk[0].assert_not_called()
    sdk[1].chat.completions.create.assert_not_called()


def test_empty_llm_configuration_does_not_create_demo_insight(sdk, monkeypatch):
    monkeypatch.setattr("analyzers.player_insight_analyzer.get_settings", lambda: Settings())
    result = analyze_player_comments([comment("one", "我喜欢新的合作玩法。")])
    assert result.status == "unavailable" and result.analysis is None
    sdk[0].assert_not_called()


@pytest.mark.parametrize("error,code", [
    (APITimeoutError(request=SimpleNamespace(headers={}, url="https://example.test", method="POST")), "timeout"),
    (APIConnectionError(request=SimpleNamespace(headers={}, url="https://example.test", method="POST")), "connection_error"),
    (RuntimeError("test-secret-not-real"), "api_error"),
])
def test_llm_failures_return_safe_errors_without_fake_analysis(sdk, caplog, error, code):
    row = comment("one", "我喜欢新的合作玩法。")
    sdk[1].chat.completions.create.side_effect = error

    result = analyze_player_comments([row])

    assert result.status == "error" and result.error_code == code
    assert result.analysis is None and not result.eligible_for_real_analysis
    assert "test-secret-not-real" not in result.model_dump_json() + caplog.text


@pytest.mark.parametrize("status", [401, 429, 500])
def test_http_failures_are_safe(sdk, status):
    request = SimpleNamespace(headers={}, url="https://example.test", method="POST")
    sdk[1].chat.completions.create.side_effect = APIStatusError(
        "test-secret-not-real", response=SimpleNamespace(status_code=status, headers={}, request=request,
                                                        history=[], next_request=None),
        body={"secret": "test-secret-not-real"},
    )
    result = analyze_player_comments([comment("one", "中性测试评论。")])
    assert result.status == "error" and f"HTTP {status}" in result.errors[0]
    assert "test-secret-not-real" not in result.model_dump_json()


@pytest.mark.parametrize("changes", [
    {"evidence": [{"comment_id": "comment_000000000000000000000000", "quote": "伪造评论", "sentiment": "positive"}]},
    {"sentiment": {"positive": 99, "neutral": 0, "negative": 0}},
    {"game_name": "Dota 2"}, {"is_mock_analysis": True},
    {"potential_needs": [{"text": "输入评论提到：确定需要新地图", "comment_ids": ["comment_000000000000000000000001"]}]},
    {"pain_points": [{"text": "输入评论提到：https://foreign.test/claim", "comment_ids": ["comment_000000000000000000000001"]}]},
])
def test_model_cannot_invent_quote_count_game_provenance_or_links(changes):
    rows = [comment("one", "匹配等待时间太长，希望增加状态说明")]
    with pytest.raises(ValidationError):
        validate_player_insight_output(payload(rows, ["negative"]) | changes, inputs(rows))


def test_frequent_question_requires_distinct_comment_content():
    rows = [comment("one", "同一条评论重复复制。"), comment("two", "同一条评论重复复制。")]
    model_input = inputs(rows)
    malformed = payload(rows, ["neutral", "neutral"], frequent_questions=[{
        "text": "输入评论提到：什么时间开放",
        "comment_ids": [row.comment_id for row in model_input],
    }])
    with pytest.raises(ValidationError, match="两条不同内容"):
        validate_player_insight_output(malformed, model_input)


def test_mock_results_are_explicit_and_require_opt_in(sdk):
    rows = generate_mock_discussions(50)[:1]
    skipped = analyze_player_comments(rows)
    assert skipped.status == "skipped" and skipped.is_mock is True
    sdk[0].assert_not_called()

    sdk[1].chat.completions.create.return_value = api_reply(payload(rows, ["neutral"]))
    result = analyze_player_comments(rows, allow_mock=True)
    assert result.status == "mock_analysis" and result.is_mock is True
    assert result.analysis.is_mock_analysis is True and not result.eligible_for_real_analysis
    assert any("模拟分析" in warning for warning in result.warnings)


def test_rejects_mixed_games_mixed_provenance_and_news_rows_without_sdk(sdk):
    valid = comment("one", "一条社区讨论。")
    cases = [
        [valid, comment("dota", "另一游戏的社区讨论。", game="Dota 2")],
        [valid, comment("mock", "模拟社区讨论。", is_mock=True)],
        [valid.model_copy(update={"source_type": "news"})],
    ]
    for rows in cases:
        result = analyze_player_comments(rows, allow_mock=True)
        assert result.status == "error" and result.analysis is None
    sdk[0].assert_not_called()


def test_dedup_limit_and_original_mapping_are_explicit(sdk):
    row = comment("one", "匹配等待时间长，希望增加状态说明。")
    duplicate = row
    sdk[1].chat.completions.create.return_value = api_reply(payload([row], ["negative"]))
    result = analyze_player_comments([row, duplicate], max_comments=1)
    assert result.received_count == 2 and result.duplicate_count == 1
    assert len(result.input_comments) == 1 and result.input_comments[0].original == row

    long = comment("long", "很长的评论。" * 1000)
    sdk[1].chat.completions.create.return_value = api_reply(payload([long], ["neutral"]))
    long_result = analyze_player_comments([long], max_comments=1)
    assert long_result.input_comments[0].truncated
    assert long_result.input_comments[0].original.content == long.content


def test_direct_and_nested_pydantic_validation_rechecks_input_context(sdk):
    rows = [comment("one", "中性评论。")]
    output = payload(rows)
    validated = validate_player_insight_output(output, inputs(rows))
    assert validated.model_copy().model_dump() == validated.model_dump()
    with pytest.raises(ValidationError):
        type(validated).model_validate(validated.model_dump())


@pytest.mark.parametrize("field", ["version_feedback", "activity_feedback", "feature_requests"])
def test_feedback_and_requested_improvements_keep_exact_comment_references(sdk, field):
    rows = [comment("positive", "版本更新后不卡了，活动奖励也不错，希望增加状态说明。")]
    expected = {"text": "输入评论提到：" + {"version_feedback": "版本更新后不卡了",
                "activity_feedback": "活动奖励不错", "feature_requests": "希望增加状态说明"}[field],
                "comment_ids": [comment_id(rows[0])]}
    sdk[1].chat.completions.create.return_value = api_reply(payload(rows, ["positive"]) | {field: [expected]})
    result = analyze_player_comments(rows)
    assert result.status == "success"
    assert getattr(result.analysis, field)[0].comment_ids == [comment_id(rows[0])]


@pytest.mark.parametrize("raw", ["not-json", "[]", "{}", '{"a":1,"a":2}', '"text"', "x" * 50001])
def test_invalid_or_duplicate_json_never_becomes_analysis(sdk, raw):
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=raw, refusal=None),
                                                       finish_reason="stop")])
    sdk[1].chat.completions.create.return_value = response
    result = analyze_player_comments([comment("one", "社区讨论。")])
    assert result.status == "error" and result.error_code == "invalid_output" and result.analysis is None


@pytest.mark.parametrize("finish_reason,refusal,code", [
    ("length", None, "incomplete_output"), ("content_filter", None, "incomplete_output"),
    ("stop", "refused", "refusal"),
])
def test_partial_and_refused_output_is_not_accepted(sdk, finish_reason, refusal, code):
    rows = [comment("one", "社区讨论。")]
    response = api_reply(payload(rows))
    response.choices[0].finish_reason = finish_reason
    response.choices[0].message.refusal = refusal
    sdk[1].chat.completions.create.return_value = response
    assert analyze_player_comments(rows).error_code == code


def test_sentiment_boolean_and_nonliteral_quotes_are_rejected():
    rows = [comment("one", "这是原始评论，没有添加文字。")]
    malformed = payload(rows, sentiment={"positive": True, "neutral": 0, "negative": 0})
    with pytest.raises(ValidationError):
        validate_player_insight_output(malformed, inputs(rows))
    malformed = payload(rows)
    malformed["evidence"][0]["quote"] = "这是原始评论，我添加了文字。"
    with pytest.raises(ValidationError, match="逐字"):
        validate_player_insight_output(malformed, inputs(rows))


def test_evidence_must_cover_every_submitted_comment_once():
    rows = [comment("one", "评论一。"), comment("two", "评论二。")]
    malformed = payload(rows)
    malformed["evidence"] = [malformed["evidence"][0]] * 2
    with pytest.raises(ValidationError, match="每条"):
        validate_player_insight_output(malformed, inputs(rows))


def test_identity_and_text_prefix_cannot_be_reassigned():
    row = comment("one", "这是原始评论。")
    with pytest.raises(ValidationError):
        InputComment(comment_id=comment_id(row), original=row, submitted_text="伪造原文", truncated=True)
    with pytest.raises(ValidationError):
        InputComment(comment_id="comment_000000000000000000000000", original=row,
                     submitted_text=row.content, truncated=False)


def test_thread_url_does_not_collapse_distinct_comments_but_copies_do(sdk):
    row = comment("one", "匹配等待太久，希望改进。")
    other = comment("two", "匹配等待很久，希望增加状态说明。")
    other = ContentItem.model_validate(other.model_dump() | {"source_url": row.source_url})
    duplicate = ContentItem.model_validate(row.model_dump() | {"external_id": "copied"})
    sdk[1].chat.completions.create.return_value = api_reply(payload([row, other], ["negative", "negative"]))
    result = analyze_player_comments([row, other, duplicate])
    assert result.status == "success" and result.duplicate_count == 1
    assert len(result.input_comments) == 2


def test_max_comment_and_global_character_limits_are_reported(sdk):
    rows = [comment(str(i), f"{i} 希望改善体验。" + "正文" * 1400) for i in range(16)]
    selected_rows = rows[:12]
    sdk[1].chat.completions.create.return_value = api_reply(payload(selected_rows))
    result = analyze_player_comments(rows, max_comments=20)
    assert result.status == "success" and len(result.input_comments) == 12
    assert sum(len(row.submitted_text) for row in result.input_comments) <= 24000
    assert result.limited_count == 4 and any("4 条" in message for message in result.warnings)
    request = sdk[1].chat.completions.create.call_args.kwargs
    sent = json.loads(request["messages"][1]["content"])
    assert all("sentiment" not in row and "like_count" not in row for row in sent["comments"])
    assert "角色要求" in request["messages"][0]["content"]


def test_conflicting_same_identity_and_missing_truth_flag_are_rejected(sdk):
    first = comment("one", "第一条内容。")
    conflict = first.model_copy(update={"content": "相同 ID 但不同内容。"})
    assert analyze_player_comments([first, conflict]).status == "error"
    raw = first.model_dump()
    del raw["is_mock"]
    assert analyze_player_comments([raw]).status == "error"
    sdk[0].assert_not_called()
