"""Stage five regressions: actual temp SQLite and explicitly injected SDK failures."""

from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError
from sqlalchemy import update

from agents import intelligence_agent as agent
from agents.intelligence_models import AgentDecision, StatisticClaim, ToolQuery, VerifyArguments
from database.models import ContentRecord
from tools import game_tools
from tools.registry import ToolContext
from tests.test_intelligence_agent import (
    NOW, article, seed, draft, call, finish, configure_decisions, engine, offline_sdk,
)
from tests.test_player_insight_analyzer import comment


@pytest.mark.parametrize("query,intent,tools", [
    ("查询CS2最近7天新闻与原始来源", "news_query", ["search_game_news", "verify_evidence"]),
    ("分析CS2最近7天资讯发布趋势，不能解释为玩家热度", "trends", ["analyze_trends", "verify_evidence"]),
    ("核验CS2最近7天新闻的原文证据", "evidence_verification", ["search_game_news", "verify_evidence"]),
    ("分析CS2最近7天玩家抱怨并给出运营建议", "player_insights", ["get_player_insights", "verify_evidence"]),
    ("对CS2最近7天做综合情报分析", "comprehensive", ["search_game_news", "get_hotspots", "analyze_trends", "get_player_insights", "verify_evidence"]),
])
def test_deliverable_drives_routing_not_incidental_data_nouns(query, intent, tools):
    plan = agent.plan_task(query, as_of=NOW)
    assert plan.intent == intent and plan.planned_tools == tools
    assert not set(plan.planned_tools) & set(plan.forbidden_tools)


def test_explicit_mock_mode_propagates_without_reading_report_text(engine, offline_sdk):
    raw = article(); seed(engine, raw)
    configure_decisions(offline_sdk, [call("search_game_news"), finish(draft(game_tools.evidence_for(raw)))])
    result = agent.run_intelligence_agent("CS2最近7天新闻", engine=engine, as_of=NOW, execution_mode="mock")
    assert result.status == "success" and result.run_mode == "mock"
    assert result.execution_metadata["decision_mode"] == "mock"
    assert result.execution_metadata["tool_mode"] == "sqlite"
    assert all(row["execution_mode"] == "mock" for row in result.llm_calls)
    assert result.report.execution_metadata["decision_mode"] == "mock"
    assert not any("规则模式" in line for line in result.report.limitations)
    assert all(row.execution_mode == "sqlite" for row in result.calls)


def test_rule_mode_has_no_llm_stage(engine):
    result = agent.run_intelligence_agent("CS2最近7天新闻", engine=engine, use_llm=False, as_of=NOW)
    assert result.run_mode == "rule" and result.execution_metadata["llm_mode"] == "disabled"
    assert result.llm_calls == []


def test_no_comments_cannot_turn_news_or_mock_into_player_insights(engine):
    seed(engine, article(), comment("mock-only", "【模拟】希望改进排队", is_mock=True, published=NOW-timedelta(hours=1)))
    result = agent.run_intelligence_agent("CS2最近7天玩家抱怨并给出运营建议", engine=engine, use_llm=False, as_of=NOW)
    assert result.status == "insufficient_data" and result.report.claims == []
    assert result.evidence == []
    assert [row.tool_name for row in result.calls] == ["get_player_insights", "verify_evidence"]


def test_t39_unbacked_player_inference_is_rejected_not_sanitized(engine, offline_sdk):
    raw = article(); seed(engine, raw)
    bad = draft(game_tools.evidence_for(raw), kind="model_inference", text="推断：大家嫌排队太久，都盼着官方修好匹配。")
    configure_decisions(offline_sdk, [call("search_game_news"), finish(bad)])
    result = agent.run_intelligence_agent("分析CS2最近7天玩家关注点，不能凭新闻推断抱怨", engine=engine,
        as_of=NOW, max_tool_calls=2, execution_mode="mock")
    assert result.report is None and result.status == "limit_reached"
    assert result.calls[-1].tool_name == "verify_evidence"
    assert "claim_0:no_real_player_feedback" in result.calls[-1].result.data["issues"]


def test_player_conclusion_keeps_original_comment_identity(engine):
    raw = comment("real-comment", "匹配等待太长，希望改进。", published=NOW-timedelta(hours=1))
    seed(engine, raw)
    result = agent.run_intelligence_agent("CS2最近7天玩家反馈", engine=engine, use_llm=False, as_of=NOW)
    assert result.report.claims and result.status == "success"
    assert all(row.source_type == "community" and row.record_ref.endswith(":real-comment") for row in result.evidence)
    assert result.calls[0].result.data["comments"][0]["comment_id"] == result.evidence[0].record_ref


def test_duplicate_defaults_are_canonicalized_and_handler_runs_once(engine, monkeypatch):
    seed(engine, article())
    native = game_tools.search_game_news
    handler = MagicMock(side_effect=native)
    monkeypatch.setattr(game_tools, "search_game_news", handler)
    context = ToolContext(engine, agent.plan_task("CS2最近7天新闻", as_of=NOW), prevent_duplicates=True)
    registry = game_tools.build_registry()
    assert registry.execute("search_game_news", {"game_name":"CS2"}, context).status == "success"
    assert registry.execute("search_game_news", ToolQuery(game_name="CS2").model_dump(), context).errors[0].code == "duplicate_call"
    handler.assert_called_once()


def test_only_transient_timeout_retries_once(engine, monkeypatch):
    handler = MagicMock(side_effect=TimeoutError("private"))
    monkeypatch.setattr(game_tools, "search_game_news", handler)
    context = ToolContext(engine, agent.plan_task("CS2最近7天新闻", as_of=NOW), prevent_duplicates=True)
    registry = game_tools.build_registry()
    for _ in range(2):
        assert registry.execute("search_game_news", {"game_name":"CS2"}, context).errors[0].code == "tool_timeout"
    assert registry.execute("search_game_news", {"game_name":"CS2"}, context).errors[0].code == "duplicate_call"
    assert handler.call_count == 2


def test_unrelated_tool_cannot_expand_single_news_task(engine):
    context = ToolContext(engine, agent.plan_task("CS2最近7天新闻", as_of=NOW), prevent_duplicates=True)
    result = game_tools.build_registry().execute("get_player_insights", {"game_name":"CS2"}, context)
    assert result.errors[0].code == "tool_not_permitted" and not context.evidence


@pytest.mark.parametrize("payload", [
    {"action":"finish","reason":"done"},
    {"action":"tool","reason":42,"tool_name":"search_game_news"},
    {"action":"tool","reason":"bad","tool_name":"search_game_news","arguments":[]},
])
def test_structured_decisions_reject_missing_or_wrong_types(payload):
    with pytest.raises(ValidationError):
        AgentDecision.model_validate(payload)


def test_statistics_require_query_scope_and_detect_changed_base_record(engine):
    raw = article(); seed(engine, raw)
    context = ToolContext(engine, agent.plan_task("CS2最近7天资讯趋势", as_of=NOW))
    registry = game_tools.build_registry()
    result = registry.execute("analyze_trends", {"game_name":"CS2"}, context)
    provenance = result.provenance
    assert provenance["published_to"] == NOW.isoformat() and provenance["data_scope"] == "real"
    assert provenance["records"][0]["record_ref"].endswith(":news")
    good = StatisticClaim(query_id=provenance["query_id"], metric="publication_count", value=1)
    args = VerifyArguments(claims=[], statistics=[good]).model_dump(mode="json")
    assert registry.execute("verify_evidence", args, context).data["valid"]
    with engine.begin() as connection:
        connection.execute(update(ContentRecord).values(content="Changed base record"))
    checked = registry.execute("verify_evidence", args, context)
    assert not checked.data["valid"] and "statistic_0:query_records_missing_or_changed" in checked.data["issues"]


def test_news_url_does_not_prove_query_statistics(engine):
    raw=article(); seed(engine,raw)
    context=ToolContext(engine,agent.plan_task("CS2最近7天新闻",as_of=NOW))
    ev=game_tools.evidence_for(raw); context.evidence[ev.evidence_id]=ev
    claims=draft(ev,kind="model_inference",text="推断：真实社区评论样本数为0。").claims
    checked=game_tools.build_registry().execute("verify_evidence",VerifyArguments(claims=claims).model_dump(mode="json"),context)
    assert not checked.data["valid"] and "claim_0:statistic_requires_query_reference" in checked.data["issues"]


def test_fabricated_query_id_never_validates(engine):
    context=ToolContext(engine,agent.plan_task("CS2最近7天资讯趋势",as_of=NOW))
    arguments=VerifyArguments(claims=[],statistics=[StatisticClaim(query_id="query_"+"0"*20,metric="publication_count",value=99)])
    result=game_tools.build_registry().execute("verify_evidence",arguments.model_dump(mode="json"),context)
    assert not result.data["valid"]
