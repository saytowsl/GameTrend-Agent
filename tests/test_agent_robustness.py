"""Offline fault injection: real agent/service/registry, synthetic SDK and temp SQLite."""

from datetime import timedelta
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic import HttpUrl
from sqlalchemy import create_engine, delete

from agents import intelligence_agent as agent
from agents.intelligence_models import SearchResult, ToolQuery, ToolResult, VerifyArguments
from database.db import init_db
from database.models import ContentRecord
from services import ingestion_service
from tools import game_tools
from tools.registry import ToolContext, ToolRegistry, ToolSpec
from tests.test_intelligence_agent import NOW, article, draft, call, finish, configure_decisions, offline_sdk, engine
from tests.test_player_insight_analyzer import comment


def seed(engine, *rows):
    assert ingestion_service.save_content_items(list(rows), engine).inserted_count == len(rows)


@pytest.mark.parametrize("task", ["最近游戏有什么值得关注的？", "分析不存在的游戏 XYZ 最近一周的热度。"])
def test_unclear_or_unknown_game_never_calls_model_or_tools(engine, offline_sdk, task):
    result = agent.run_intelligence_agent(task, engine=engine, use_llm=True, as_of=NOW)
    assert result.status == "needs_input" and not result.calls and not result.llm_calls and result.report is None
    assert "请明确指定一款游戏" in result.errors[0]
    offline_sdk.assert_not_called()


@pytest.mark.parametrize("body", ["not JSON", "{}", '{"action":"tool","tool_name":"search_game_news","arguments":{}}',
    '{"action":"finish","reason":"done","report":null}',
    '{"action":"tool","reason":"first","tool_name":"search_game_news"}\n{"action":"finish","reason":"second"}',
    '{"action":"finish","action":"tool","reason":"duplicate"}'])
def test_bad_llm_messages_are_rejected_not_repaired(engine, offline_sdk, body):
    offline_sdk.side_effect = None
    offline_sdk.return_value.chat.completions.create.return_value = SimpleNamespace(choices=[SimpleNamespace(
        finish_reason="stop", message=SimpleNamespace(content=body, refusal=None))])
    result = agent.run_intelligence_agent("CS2 最近7天资讯", engine=engine, as_of=NOW)
    assert result.status == "error" and result.report is None and not result.calls
    assert result.llm_calls[0]["error_code"] == "invalid_output"
    assert offline_sdk.return_value.chat.completions.create.call_count == 1


def test_unknown_tool_name_is_recorded_and_not_executed(engine, offline_sdk):
    configure_decisions(offline_sdk, [{"action":"tool", "reason":"bad name", "tool_name":"run_sql", "arguments":{}}])
    result = agent.run_intelligence_agent("CS2 最近7天资讯", engine=engine, as_of=NOW)
    assert result.status == "error" and len(result.calls) == 1 and result.report is None
    assert result.calls[0].result.errors[0].code == "unregistered_tool"


@pytest.mark.parametrize("arguments", [{"game_name":"CS2", "limit":0}, {"game_name":"CS2", "limit":True},
    {"game_name":"CS2", "data_scope":"mock"}, {"game_name":"XYZ"}, {"game_name":"CS2", "window":"30d"}])
def test_invalid_parameters_never_invoke_handler(engine, offline_sdk, arguments):
    handler = MagicMock(side_effect=AssertionError("invalid args must not execute"))
    registry = ToolRegistry()
    registry.register(ToolSpec("search_game_news", "test", ToolQuery, SearchResult, handler))
    configure_decisions(offline_sdk, [{"action":"tool", "reason":"bad params", "tool_name":"search_game_news", "arguments":arguments}]*4)
    result = agent.run_intelligence_agent("CS2 最近7天资讯", engine=engine, registry=registry, max_tool_calls=2, as_of=NOW)
    assert result.status == "limit_reached" and result.report is None
    assert result.calls[0].result.errors[0].code in {"invalid_arguments", "scope_mismatch"}
    handler.assert_not_called()


def test_actual_sqlite_missing_table_is_safe_not_empty_success(tmp_path, offline_sdk):
    broken = create_engine("sqlite:///"+str(tmp_path/"no_tables.db"))
    configure_decisions(offline_sdk, [call("search_game_news"), finish(draft(game_tools.evidence_for(article())))])
    try:
        result = agent.run_intelligence_agent("CS2 最近7天资讯", engine=broken, max_tool_calls=2, as_of=NOW)
        assert result.calls[0].result.status == "error"
        assert result.calls[0].result.errors[0].code == "tool_execution_error"
        assert result.report is None and result.status == "limit_reached"
    finally:
        broken.dispose()


def test_tool_timeout_exception_is_contained(engine, offline_sdk, monkeypatch, caplog):
    def timeout(*args, **kwargs):
        raise TimeoutError("fixture-secret-never-echo")
    monkeypatch.setattr(game_tools, "query_fused_data", timeout)
    configure_decisions(offline_sdk, [call("search_game_news"), finish(draft(game_tools.evidence_for(article())))])
    result = agent.run_intelligence_agent("CS2 最近7天资讯", engine=engine, max_tool_calls=2, as_of=NOW)
    assert result.calls[0].result.status == "error" and result.report is None
    assert "fixture-secret-never-echo" not in result.model_dump_json()+caplog.text


@pytest.mark.parametrize("mutation", ["unknown_id", "foreign_url", "mismatched_quote", "removed_db_record"])
def test_wrong_evidence_cannot_be_released_after_actual_query(engine, offline_sdk, monkeypatch, mutation):
    raw = article(); seed(engine, raw)
    ev = game_tools.evidence_for(raw)
    bad = draft(ev)
    if mutation == "unknown_id":
        bad.claims[0].citations[0].evidence_id = "ev_"+"0"*20
    elif mutation == "foreign_url":
        bad.claims[0].citations[0].evidence_url = HttpUrl("https://absent.invalid/news")
    elif mutation == "mismatched_quote":
        bad.claims[0].text = "Invented unsupported original quote."
    else:
        original = game_tools.verify_evidence
        def after_delete(options, context):
            with engine.begin() as connection:
                connection.execute(delete(ContentRecord))
            return original(options, context)
        monkeypatch.setattr(game_tools, "verify_evidence", after_delete)
    configure_decisions(offline_sdk, [call("search_game_news"), finish(bad)])
    result = agent.run_intelligence_agent("CS2 最近7天资讯", engine=engine, max_tool_calls=2, as_of=NOW)
    assert result.status == "limit_reached" and result.report is None
    assert result.calls[-1].tool_name == "verify_evidence"
    assert result.calls[-1].result.data["valid"] is False and result.calls[-1].result.data["issues"]


def test_invalid_draft_can_only_be_replaced_by_validated_revision(engine, offline_sdk):
    raw=article(); seed(engine,raw); ev=game_tools.evidence_for(raw)
    configure_decisions(offline_sdk,[call("search_game_news"),finish(draft(ev,text="False quote")),finish(draft(ev))])
    result=agent.run_intelligence_agent("CS2 最近7天资讯",engine=engine,max_tool_calls=4,as_of=NOW)
    assert result.report and all(claim.text != "False quote" for claim in result.report.claims)
    assert [record.result.data.get("valid") for record in result.calls if record.tool_name=="verify_evidence"]==[False,True]


def test_budget_stops_repeated_model_queries(engine, offline_sdk):
    seed(engine, article())
    configure_decisions(offline_sdk, [call("search_game_news")]*12)
    result = agent.run_intelligence_agent("CS2 最近7天资讯", engine=engine, max_tool_calls=3, as_of=NOW)
    assert result.status=="limit_reached" and result.report is None
    assert len(result.calls)==2 and offline_sdk.return_value.chat.completions.create.call_count==3


def test_real_and_mock_queries_remain_separate_in_temp_sqlite(engine):
    real=comment("real-boundary","真实夹具反馈：匹配等待，希望改进。",published=NOW-timedelta(hours=1))
    mock=comment("mock-boundary","模拟夹具反馈：希望获得奖励。",is_mock=True,published=NOW-timedelta(hours=1))
    seed(engine,real,mock)
    from services.data_fusion_service import query_fused_data
    for scope, expected in (("real",False),("mock",True)):
        report=query_fused_data({"game_name":"CS2","source_type":"community","data_scope":scope},engine=engine)
        assert report.status=="success" and len(report.items)==1 and report.items[0].is_mock is expected
    context=ToolContext(engine,agent.plan_task("CS2 最近7天玩家分析",as_of=NOW))
    result=game_tools.build_registry().execute("get_player_insights",{"game_name":"CS2","window":"7d"},context)
    assert result.status=="success" and len(result.evidence)==1 and not result.evidence[0].is_mock
    assert result.evidence[0].excerpt==real.content


def test_mock_payload_from_compromised_handler_is_rejected(engine):
    evidence=game_tools.evidence_for(article())
    raw=ToolResult(tool_name="search_game_news",status="success",data=SearchResult(items=[],matched_count=1,truncated=False).model_dump(),evidence=[evidence]).model_dump()
    raw["evidence"][0]["is_mock"]=True
    handler=MagicMock(return_value=SimpleNamespace(model_dump=lambda:raw))
    registry=ToolRegistry(); registry.register(ToolSpec("search_game_news","bad fixture",ToolQuery,SearchResult,handler))
    context=ToolContext(engine,agent.plan_task("CS2 最近7天资讯",as_of=NOW))
    result=registry.execute("search_game_news",{"game_name":"CS2"},context)
    assert result.status=="error" and not context.evidence


def test_empty_real_comment_query_never_substitutes_available_mocks(engine):
    seed(engine,comment("mock-only","模拟玩家希望改进匹配",is_mock=True,published=NOW-timedelta(hours=1)))
    context=ToolContext(engine,agent.plan_task("CS2 最近7天玩家分析",as_of=NOW))
    result=game_tools.build_registry().execute("get_player_insights",{"game_name":"CS2"},context)
    assert result.status=="insufficient_data" and result.data["sample_count"]==0
    assert result.evidence==[] and not context.evidence
