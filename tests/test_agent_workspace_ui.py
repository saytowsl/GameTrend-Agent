"""Presentation tests use actual Agent results or explicitly labelled injected test inputs."""

from copy import deepcopy
from datetime import timedelta

import pytest
from streamlit.testing.v1 import AppTest

from agents import intelligence_agent as agent
from config import Settings
from tools.game_tools import evidence_for
from ui_pages import agent as page
from ui_pages.agent_viewmodel import build_view, state
from tests.test_dashboard import workspace, open_page, element
from tests.test_intelligence_agent import NOW, article, seed, engine, offline_sdk, configure_decisions, call, finish, draft


def displayed(at):
    return " ".join(str(node.value) for group in (at.text,at.caption,at.markdown,at.info,at.warning,at.code) for node in group)


def display_result(result):
    # Explicit test result injection; never used by the production page/runtime.
    def render(result):
        from ui_pages.agent import show_result
        from config import Settings
        show_result(result,Settings())
    return AppTest.from_function(render,args=(result,),default_timeout=20).run()


@pytest.mark.parametrize("status,code",[("success","success"),("partial","partial_success"),
    ("insufficient_data","insufficient_data"),("error","failed"),("limit_reached","failed"),
    ("needs_input","pending"),("pending","pending"),("running","running"),("cancelled","cancelled")])
def test_status_mapping_preserves_incomplete_failure_and_unknown_progress(status,code):
    assert state(status)["code"]==code


@pytest.mark.parametrize("mode",["rule","mock","real_llm"])
def test_modes_use_metadata_not_report_text_and_missing_total_is_not_invented(engine,offline_sdk,mode):
    raw=article(); seed(engine,raw)
    if mode!="rule":
        configure_decisions(offline_sdk,[call("search_game_news"),finish(draft(evidence_for(raw)))])
    result=agent.run_intelligence_agent("查询CS2最近7天新闻",engine=engine,use_llm=mode!="rule",as_of=NOW,execution_mode=mode)
    # real_llm here is explicitly an injected presentation path with an offline
    # SDK; it does not count as an online model test.
    before=result.model_dump_json(); view=build_view(result)
    assert view["mode"]=={"rule":"Rule","mock":"Mock","real_llm":"Real LLM"}[mode]
    assert view["duration"]=="未提供" and view["is_verified"]
    assert view["requests"]==(0 if mode=="rule" else 2)
    at=display_result(result)
    assert not at.exception
    assert any(metric.label=="运行模式" and metric.value==view["mode"] for metric in at.metric)
    assert "原始事实" in displayed(at) and "ev_" in displayed(at)
    assert result.model_dump_json()==before


def test_empty_evidence_reason_comes_from_actual_sqlite_insufficiency(engine):
    result=agent.run_intelligence_agent("CS2最近7天新闻",engine=engine,use_llm=False,as_of=NOW)
    at=display_result(result);view=build_view(result)
    assert not at.exception and view["state"]["code"]=="insufficient_data"
    assert "本次任务未获得可引用证据，当前不发布未经支持的事实结论。" in displayed(at)
    assert any("查询游戏资讯返回数据不足" in reason for reason in view["reasons"])
    assert view["stages"][-1]["code"]=="insufficient_data"


def test_partial_is_never_full_success_when_budget_omits_goals(engine):
    seed(engine,article())
    result=agent.run_intelligence_agent("CS2最近7天综合情报分析",engine=engine,use_llm=False,max_tool_calls=2,as_of=NOW)
    assert result.status=="partial"
    view=build_view(result)
    assert view["state"]["code"]==view["stages"][-1]["code"]=="partial_success"
    at=display_result(result)
    assert not at.exception and "部分完成" in displayed(at)


@pytest.mark.parametrize("error_type,expected",[(TimeoutError,"tool_timeout"),(RuntimeError,"tool_execution_error")])
def test_failed_tools_display_actual_errors_without_secret(engine,monkeypatch,error_type,expected):
    from tools import game_tools
    def fail(*args,**kwargs): raise error_type("private-never-render")
    monkeypatch.setattr(game_tools,"search_game_news",fail)
    result=agent.run_intelligence_agent("CS2最近7天新闻",engine=engine,use_llm=False,as_of=NOW)
    at=display_result(result)
    assert not at.exception and expected in displayed(at)
    assert "private-never-render" not in displayed(at)
    assert build_view(result)["stages"][2]["code"]=="failed"


def test_duplicate_attempt_is_visible_with_no_fabricated_new_evidence(engine,offline_sdk):
    seed(engine,article())
    configure_decisions(offline_sdk,[call("search_game_news")]*3)
    result=agent.run_intelligence_agent("CS2最近7天新闻",engine=engine,max_tool_calls=3,as_of=NOW,execution_mode="mock")
    at=display_result(result)
    assert not at.exception and "重复查询已拦截" in displayed(at)
    assert build_view(result)["evidence"]==1 and not result.report


def test_failed_verification_does_not_publish_injected_fact(engine,offline_sdk):
    raw=article();seed(engine,raw)
    configure_decisions(offline_sdk,[call("search_game_news"),finish(draft(evidence_for(raw),text="Invented unsupported fact"))])
    result=agent.run_intelligence_agent("CS2最近7天新闻",engine=engine,max_tool_calls=2,as_of=NOW,execution_mode="mock")
    view=build_view(result);at=display_result(result)
    assert not at.exception and not view["is_verified"] and view["claims"]==[]
    assert view["stages"][3]["code"]=="failed"
    assert result.report is None


def test_adapter_does_not_show_unsupported_fact_even_in_injected_inconsistent_report(engine):
    raw=article();seed(engine,raw)
    result=agent.run_intelligence_agent("CS2最近7天新闻",engine=engine,use_llm=False,as_of=NOW)
    injected=result.model_copy(deep=True)
    injected.report.claims[0].text="Not in original evidence; explicit bad UI test input."
    assert build_view(injected)["claims"]==[] and build_view(injected)["suppressed_claims"]==1


def test_mock_tool_metadata_prevents_test_payload_becoming_real_source_facts(engine):
    seed(engine,article())
    result=agent.run_intelligence_agent("CS2最近7天新闻",engine=engine,use_llm=False,as_of=NOW)
    # Explicit presentation-only mutation, not a claimed real model/tool run.
    injected=result.model_copy(update={"execution_metadata":{"tool_mode":"mock_tool"}})
    at=display_result(injected)
    assert build_view(injected)["claims"]==[]
    assert not at.exception and "当前结果为测试输入" in displayed(at)


def test_long_titles_reports_html_and_sensitive_payload_remain_safe(engine):
    raw=article(title="CS2 更新 <script>alert('x')</script> "+"标题边界"*70,content="CS2 gameplay patch fixes matchmaking crashes. "+"Long source line "*60)
    seed(engine,raw)
    result=agent.run_intelligence_agent("CS2最近7天热点和三个内容运营建议",engine=engine,use_llm=False,as_of=NOW)
    at=display_result(result)
    assert not at.exception and result.evidence
    # Ingestion already removes source HTML; the rendering helper also escapes
    # raw strings before the small application-owned HTML wrappers.
    assert page.html("<script>alert('x')</script>",Settings()).startswith("&lt;script&gt;")
    assert not any("<script>" in node.value for node in at.markdown)
    safe=page.payload({"headers":{"Authorization":"Bearer fake-token"},"LLM_API_KEY":"private","nested":["Bearer abcdefghijklmnop"]},Settings())
    assert "private" not in str(safe) and "abcdefghijklmnop" not in str(safe)


def test_examples_fill_input_without_request_until_submission(workspace,monkeypatch):
    native=page.run_intelligence_agent
    calls=[]
    def worker(*args,**kwargs): calls.append(args[0]);return native(*args,**kwargs)
    monkeypatch.setattr(page,"run_intelligence_agent",worker)
    at=open_page("agent")
    element(at.button,"agent_example_1").click().run()
    assert not at.exception and calls==[]
    assert at.chat_input[0].proto.set_value and at.chat_input[0].proto.value==page.EXAMPLES[1][1]
    at.chat_input[0].set_value(page.EXAMPLES[1][1]).run()
    assert calls==[page.EXAMPLES[1][1]]
    assert "请明确指定一款游戏" in displayed(at)


def test_structured_composer_fills_selected_scope_and_executes_real_temp_tools(workspace,monkeypatch):
    monkeypatch.setattr(page,"evaluation_time",lambda:NOW)
    at=open_page("agent")
    element(at.selectbox,"agent_compose_game").set_value("Dota 2")
    element(at.selectbox,"agent_compose_window").set_value("最近30天")
    element(at.selectbox,"agent_compose_goal").set_value("资讯发布趋势").run()
    element(at.button,"agent_compose_fill").click().run()
    query=at.chat_input[0].proto.value
    assert "Dota 2" in query and "最近30天" in query and "资讯发布趋势" in query
    at.chat_input[0].set_value(query).run()
    assert not at.exception
    result=at.session_state["agent_runs"][-1]
    assert result.plan.game_name=="Dota 2" and result.plan.window=="30d"
    assert [call.tool_name for call in result.calls]==["analyze_trends","verify_evidence"]


def test_hotspot_trend_report_uses_actual_tool_counts_and_no_fake_heat(engine):
    seed(engine,article())
    result=agent.run_intelligence_agent("CS2最近7天综合情报分析",engine=engine,use_llm=False,as_of=NOW)
    at=display_result(result)
    assert not at.exception and len(at.get("plotly_chart"))==1
    assert "暂无真实玩家热度数据" in displayed(at)
    assert "推断置信度 · 未提供" in displayed(at)


def test_missing_attempt_metadata_shows_unprovided_instead_of_guessing(engine):
    result=agent.run_intelligence_agent("CS2最近7天新闻",engine=engine,use_llm=False,as_of=NOW)
    result=result.model_copy(update={"llm_calls":[{"status":"success"}]})
    assert build_view(result)["requests"] is None
