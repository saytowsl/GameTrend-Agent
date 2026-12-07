"""One-agent workflows: offline LLM/tool mocks plus real temporary SQLite tools."""

from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic import HttpUrl
from sqlalchemy import create_engine, update

from agents import intelligence_agent as agent
from agents.intelligence_models import (
    AgentDecision, Citation, Evidence, IntelligenceReport, ReportClaim, SearchResult,
    TaskPlan, ToolQuery, ToolResult, VerificationResult, VerifyArguments,
)
from config import Settings
from database.db import get_session, init_db
from database.models import ContentRecord
from services import ingestion_service, llm_service
from tools import game_tools
from tools.game_tools import build_registry, evidence_for
from tools.registry import ToolContext, ToolRegistry, ToolSpec
from utils import llm_client
from tests.test_hotspot_analyzer import item
from tests.test_player_insight_analyzer import comment
from tests.test_dashboard import element, open_page, workspace

NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)
TASK = "分析 CS2 最近 7 天的游戏热点，找出主要关注问题，并给出三个内容运营建议。"


@pytest.fixture(autouse=True)
def offline_sdk(monkeypatch):
    llm_client.close_llm_clients()
    sdk = MagicMock(side_effect=AssertionError("No real model requests in tests"))
    monkeypatch.setattr(llm_client, "OpenAI", sdk)
    monkeypatch.setattr(llm_service, "get_settings", lambda: Settings(enable_llm=True,
        llm_api_key="agent-test-key-not-real", llm_model="agent-test", llm_base_url="https://example.test/v1"))
    yield sdk
    llm_client.close_llm_clients()


@pytest.fixture
def engine(tmp_path):
    active = create_engine("sqlite:///"+str(tmp_path/"agent.db"))
    init_db(active)
    yield active
    active.dispose()


def article(key="news", **changes):
    values = dict(title="CS2 patch update", content="CS2 gameplay update fixes matchmaking crashes and changes maps.",
                  external_id=key, published=NOW-timedelta(hours=2)) | changes
    return item(**values)


def seed(engine, *rows):
    assert ingestion_service.save_content_items(list(rows), engine).inserted_count == len(rows)


def draft(evidence, *, text=None, kind="source_fact"):
    return IntelligenceReport(title="CS2 情报", claims=[ReportClaim(kind=kind, text=text or evidence.excerpt,
        citations=[Citation(evidence_id=evidence.evidence_id, evidence_url=evidence.evidence_url)])],
        limitations=["仅为输入证据，不证明事实真实。"])


def configure_decisions(sdk, decisions):
    sdk.side_effect = None
    sdk.return_value.chat.completions.create.side_effect = [SimpleNamespace(choices=[SimpleNamespace(
        finish_reason="stop", message=SimpleNamespace(content=json.dumps(data,ensure_ascii=False),refusal=None))]) for data in decisions]


def call(name):
    return {"action":"tool", "reason":"按任务查询实际资料", "tool_name":name,
            "arguments":{"game_name":"CS2", "window":"7d"}}


def finish(report):
    return {"action":"finish", "reason":"资料已足够，提交证据校验", "report":report.model_dump(mode="json")}


@pytest.mark.parametrize("task,game,window,goal", [
    (TASK,"CS2","7d","游戏热点分析"), ("分析CS2最近24小时版本更新","CS2","24h","版本更新分析"),
    ("Dota2 最近30天玩家关注点分析","Dota 2","30d","玩家关注点分析"),
    ("PUBG 最近一周游戏活动分析","PUBG","7d","游戏活动分析"),
    ("Apex Legends 最近一个月增长创意生成","Apex Legends","30d","增长创意生成"),
    ("星露谷综合情报报告","Stardew Valley","7d","综合情报报告"),
])
def test_six_tasks_and_natural_scopes(task,game,window,goal):
    plan=agent.plan_task(task,as_of=NOW)
    assert (plan.game_name,plan.window)==(game,window) and goal in plan.goals
    assert plan.planned_tools[-1]=="verify_evidence"


@pytest.mark.parametrize("task",["分析近期热点", "CS2 和 Dota2 最近7天热点", "CS2 最近14天热点",
                                  "CS2 最近7天和30天热点", "CS2 给出十个运营建议", "CS2 2026-12-01 新闻"])
def test_ambiguous_or_unsupported_task_requests_input(engine,task):
    result=agent.run_intelligence_agent(task,engine=engine,use_llm=False,as_of=NOW)
    assert result.status=="needs_input" and not result.calls and not result.report


def test_registry_schemas_unknown_tool_and_invalid_scope(engine):
    registry=build_registry();context=ToolContext(engine,agent.plan_task(TASK,as_of=NOW))
    assert {entry['name'] for entry in registry.catalog()}=={'search_game_news','get_hotspots','analyze_trends','get_player_insights','verify_evidence'}
    assert all(entry['parameters'] and entry['result'] for entry in registry.catalog())
    assert registry.execute('shell',{},context).errors[0].code=='unregistered_tool'
    assert registry.execute('search_game_news',{'game_name':'CS2','limit':True},context).errors[0].code=='invalid_arguments'
    assert registry.execute('search_game_news',{'game_name':'PUBG'},context).errors[0].code=='scope_mismatch'
    spec=ToolSpec('test_tool','test',ToolQuery,SearchResult,lambda *args:None)
    registry.register(spec)
    with pytest.raises(ValueError):registry.register(spec)


def test_all_sqlite_tools_and_strict_mock_isolation(engine):
    seed(engine,article(),article('other',game='Dota 2'),comment('real','匹配等待太长，希望改善进度提示。',published=NOW-timedelta(hours=1)),
         comment('mock','【模拟】希望改善游戏体验',is_mock=True,published=NOW-timedelta(hours=1)))
    registry=build_registry();context=ToolContext(engine,agent.plan_task(TASK,as_of=NOW))
    options={'game_name':'CS2','window':'7d'}
    for name in ('search_game_news','get_hotspots','analyze_trends','get_player_insights'):
        result=registry.execute(name,options,context)
        assert result.status=='success' and result.evidence
        assert all(ev.game_name=='CS2' and not ev.is_mock for ev in result.evidence)
    trend=registry.execute('analyze_trends',options,context)
    assert trend.data['metric']=='资讯发布数量' and trend.data['publication_count']==1
    assert registry.execute('get_player_insights',options,context).data['sample_count']==1
    assert len(context.evidence)==2
    claim=draft(next(iter(context.evidence.values()))).claims[0]
    assert registry.execute('verify_evidence',{'claims':[claim.model_dump(mode='json')]},context).data['valid']


def test_rules_run_real_tools_and_report_missing_comments(engine,offline_sdk):
    seed(engine,article())
    result=agent.run_intelligence_agent(TASK,engine=engine,use_llm=False,as_of=NOW)
    assert result.status=='partial' and result.mode=='rules'
    assert [record.tool_name for record in result.calls]==['search_game_news','get_hotspots','get_player_insights','verify_evidence']
    assert result.calls[-1].result.data['valid']
    assert sum(claim.kind=='operational_hypothesis' for claim in result.report.claims)==3
    assert all(claim.citations for claim in result.report.claims)
    assert any('没有真实社区评论' in text for text in result.report.limitations)
    offline_sdk.assert_not_called()


def test_rule_quotes_with_video_urls_use_actual_title_not_unlisted_links(engine):
    seed(engine,article(content='[video webm="https://media.invalid/clip"] CS2 gameplay update fixes maps.'))
    result=agent.run_intelligence_agent('CS2 最近7天热点',engine=engine,use_llm=False,as_of=NOW)
    assert result.report and result.calls[-1].result.data['valid']
    assert result.report.claims[0].text=='CS2 patch update'


def test_budget_reserves_verification_and_marks_unfinished_goals(engine):
    seed(engine,article())
    result=agent.run_intelligence_agent(TASK,engine=engine,use_llm=False,max_tool_calls=2,as_of=NOW)
    assert result.status=='partial' and len(result.calls)==2
    assert result.calls[-1].tool_name=='verify_evidence' and result.calls[-1].result.data['valid']
    assert any('未查询' in limitation for limitation in result.report.limitations)


def test_no_evidence_is_not_deterministic_report(engine):
    result=agent.run_intelligence_agent(TASK,engine=engine,use_llm=False,as_of=NOW)
    assert result.status=='insufficient_data' and result.report.claims==[]
    assert all(record.tool_name!='get_hotspots' for record in result.calls)
    assert result.calls[-1].tool_name=='verify_evidence'


def test_tool_error_is_logged_redacted_and_not_a_fake_success(engine,monkeypatch,caplog):
    def fail(*args):raise RuntimeError('agent-secret-do-not-echo')
    monkeypatch.setattr(game_tools,'search_game_news',fail)
    result=agent.run_intelligence_agent('CS2 最近7天热点',engine=engine,use_llm=False,as_of=NOW)
    assert result.calls[0].result.status=='error'
    assert result.status in {'error','partial'}
    assert 'agent-secret-do-not-echo' not in result.model_dump_json()+caplog.text


@pytest.mark.parametrize('kind,text,wrong_url',[('source_fact','Invented fact',False),
    ('model_inference','推断：玩家普遍抱怨收费。',False),('operational_hypothesis','假设：保证增长50%。',False),
    ('source_fact','CS2 gameplay update fixes matchmaking crashes and changes maps.',True)])
def test_verifier_rejects_unsupported_claims(engine,kind,text,wrong_url):
    raw=article();seed(engine,raw)
    context=ToolContext(engine,agent.plan_task(TASK,as_of=NOW));ev=evidence_for(raw);context.evidence[ev.evidence_id]=ev
    claims=draft(ev,text=text,kind=kind).claims
    if wrong_url:claims[0].citations[0].evidence_url=HttpUrl('https://invented.invalid/link')
    result=build_registry().execute('verify_evidence',VerifyArguments(claims=claims).model_dump(mode='json'),context)
    assert result.status=='success' and not result.data['valid']


def test_database_change_invalidates_evidence_snapshot(engine):
    raw=article();seed(engine,raw)
    context=ToolContext(engine,agent.plan_task(TASK,as_of=NOW));ev=evidence_for(raw);context.evidence[ev.evidence_id]=ev
    with engine.begin() as c:c.execute(update(ContentRecord).values(content='Changed source content'))
    result=build_registry().execute('verify_evidence',VerifyArguments(claims=draft(ev).claims).model_dump(mode='json'),context)
    assert not result.data['valid'] and any('changed' in issue for issue in result.data['issues'])


def test_real_sqlite_workflow_with_mock_llm_dynamic_decisions(engine,offline_sdk):
    raw=article();seed(engine,raw)
    ev=evidence_for(raw)
    configure_decisions(offline_sdk,[call('search_game_news'),call('get_hotspots'),finish(draft(ev))])
    result=agent.run_intelligence_agent('CS2 最近7天热点',engine=engine,as_of=NOW)
    assert result.status=='success' and result.mode=='llm'
    assert [record.tool_name for record in result.calls]==['search_game_news','get_hotspots','verify_evidence']
    assert result.calls[-1].result.data['valid'] and len(result.llm_calls)==3
    sent=offline_sdk.return_value.chat.completions.create.call_args_list[1].kwargs['messages'][1]['content']
    assert ev.evidence_id in sent and 'search_game_news' in sent


def test_mock_llm_and_mock_tools_complete_dispatch_workflow(engine,offline_sdk):
    ev=evidence_for(article())
    search=MagicMock(return_value=ToolResult(tool_name='search_game_news',status='success',
        data=SearchResult(items=[{'evidence_id':ev.evidence_id}],matched_count=1,truncated=False).model_dump(),evidence=[ev]))
    verify=MagicMock(return_value=ToolResult(tool_name='verify_evidence',status='success',
        data=VerificationResult(valid=True,checked_claims=1,issues=[]).model_dump()))
    registry=ToolRegistry()
    registry.register(ToolSpec('search_game_news','Mock query only in test',ToolQuery,SearchResult,search))
    registry.register(ToolSpec('verify_evidence','Mock verifier only in test',VerifyArguments,VerificationResult,verify))
    configure_decisions(offline_sdk,[call('search_game_news'),finish(draft(ev))])
    result=agent.run_intelligence_agent('CS2 最近7天资讯',engine=engine,registry=registry,as_of=NOW)
    assert result.report and [record.tool_name for record in result.calls]==['search_game_news','verify_evidence']
    search.assert_called_once();verify.assert_called_once()
    assert result.evidence[0].evidence_id==ev.evidence_id


def test_unknown_tool_never_executes(engine,offline_sdk):
    configure_decisions(offline_sdk,[{'action':'tool','reason':'bad','tool_name':'execute_shell','arguments':{'cmd':'echo bad'}}])
    result=agent.run_intelligence_agent(TASK,engine=engine,as_of=NOW)
    assert result.status=='error' and result.calls[0].result.errors[0].code=='unregistered_tool'
    assert not result.report


def test_scope_change_rejected_and_bounded(engine,offline_sdk):
    configure_decisions(offline_sdk,[{'action':'tool','reason':'bad scope','tool_name':'search_game_news',
                                    'arguments':{'game_name':'PUBG','window':'7d'}}])
    result=agent.run_intelligence_agent(TASK,engine=engine,max_tool_calls=2,as_of=NOW)
    assert result.calls[0].result.errors[0].code=='scope_mismatch'
    assert len(result.calls)<=2 and not result.report


def test_infinite_tool_requests_stop_at_budget(engine,offline_sdk):
    seed(engine,article())
    configure_decisions(offline_sdk,[call('search_game_news')]*10)
    result=agent.run_intelligence_agent(TASK,engine=engine,max_tool_calls=3,as_of=NOW)
    assert result.status=='limit_reached' and len(result.calls)==2 and not result.report
    assert offline_sdk.return_value.chat.completions.create.call_count==3


def test_unverified_report_not_released_and_can_be_revised(engine,offline_sdk):
    raw=article();seed(engine,raw);ev=evidence_for(raw)
    configure_decisions(offline_sdk,[call('search_game_news'),finish(draft(ev,text='Invented fact')),finish(draft(ev))])
    result=agent.run_intelligence_agent('CS2 最近7天版本更新',engine=engine,as_of=NOW)
    assert result.report and all(claim.text!='Invented fact' for claim in result.report.claims)
    assert [record.result.data.get('valid') for record in result.calls if record.tool_name=='verify_evidence']==[False,True]


def test_model_cannot_finish_without_a_real_query(engine,offline_sdk):
    configure_decisions(offline_sdk,[finish(draft(evidence_for(article())))])
    result=agent.run_intelligence_agent(TASK,engine=engine,as_of=NOW)
    assert result.status=='error' and not result.calls and not result.report


def test_free_text_report_fields_cannot_bypass_citation_checks(engine,offline_sdk):
    raw=article();seed(engine,raw)
    report=draft(evidence_for(raw)).model_copy(update={'title':'Guaranteed growth without evidence',
        'limitations':['Players demand new purchases without any evidence.']})
    configure_decisions(offline_sdk,[call('search_game_news'),finish(report)])
    result=agent.run_intelligence_agent('CS2 最近7天资讯',engine=engine,as_of=NOW)
    assert result.report and result.report.title=='CS2 · 7d 游戏情报'
    assert 'Guaranteed growth' not in result.report.model_dump_json()
    assert 'Players demand' not in result.report.model_dump_json()


def test_model_failure_is_visible_not_rule_success(engine,offline_sdk):
    offline_sdk.side_effect=None
    offline_sdk.return_value.chat.completions.create.side_effect=RuntimeError('secret-not-echo')
    result=agent.run_intelligence_agent(TASK,engine=engine,as_of=NOW)
    assert result.status=='error' and result.mode=='llm' and not result.report
    assert 'secret-not-echo' not in result.model_dump_json()


def test_invalid_tool_output_cannot_enter_evidence_ledger(engine):
    registry=ToolRegistry();context=ToolContext(engine,agent.plan_task(TASK,as_of=NOW))
    handler=MagicMock(return_value=ToolResult(tool_name='search_game_news',status='success',data={'not':'registered result'},evidence=[evidence_for(article())]))
    registry.register(ToolSpec('search_game_news','invalid return',ToolQuery,SearchResult,handler))
    result=registry.execute('search_game_news',{'game_name':'CS2'},context)
    assert result.status=='error' and not context.evidence


def test_agent_page_real_tools_history_and_no_automatic_llm(workspace,monkeypatch):
    from ui_pages import agent as page
    monkeypatch.setattr(page,'evaluation_time',lambda:NOW)
    at=open_page('agent')
    assert not at.exception and not at.chat_message
    at.chat_input[0].set_value('CS2 最近7天热点与三个内容运营建议').run()
    assert not at.exception and len(at.chat_message)==2
    text=' '.join(str(node.value) for group in (at.caption,at.text,at.info,at.warning) for node in group)
    assert '工具尝试' in text and '规则规划与报告' in text
    assert any(block.label=='Agent 任务规划' for block in at.expander)
    assert any('verify_evidence' in block.label for block in at.expander)
    element(at.button,'agent_clear').click().run()
    assert not at.chat_message
