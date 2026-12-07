"""Honest robustness audit: readonly business data, explicit fault injections, no live LLM.

Known unmet requirements are recorded as failed audit scenarios, not silently counted
as passing regression tests. No core logic is patched to change its behavior.
"""

import argparse
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def write_json(path,data):
    payload=json.dumps(data,ensure_ascii=False,indent=2)+"\n"
    assert not re.search(r"\b(?:sk-[A-Za-z0-9_-]{16,}|Bearer\s+[A-Za-z0-9_.-]{12,})",payload)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(payload)


def slow_child(marker):
    from sqlalchemy import create_engine
    from agents.intelligence_agent import plan_task
    from agents.intelligence_models import ToolQuery,SearchResult,ToolResult
    from tools.registry import ToolRegistry,ToolContext,ToolSpec
    engine=create_engine("sqlite://")
    def handler(options,context):
        marker.write_text("handler_entered")
        sleep(5)
        return ToolResult(tool_name="search_game_news",status="insufficient_data",
            data=SearchResult(items=[],matched_count=0,truncated=False).model_dump())
    registry=ToolRegistry();registry.register(ToolSpec("search_game_news","injected stall",ToolQuery,SearchResult,handler))
    registry.execute("search_game_news",{"game_name":"CS2"},ToolContext(engine,plan_task("CS2最近7天资讯")))


def main(destination):
    from sqlalchemy import create_engine
    from agents import intelligence_agent as agent
    from agents.intelligence_models import Citation,IntelligenceReport,ReportClaim,ToolQuery
    from config import Settings
    from database.db import init_db
    from services.ingestion_service import save_content_items
    from services import llm_service
    from tools.game_tools import build_registry,evidence_for
    from tools.registry import ToolContext
    from utils import llm_client
    from utils.normalizer import ContentItem

    logging.basicConfig(level=logging.WARNING)
    db=ROOT/"data/gametrend.db"
    before=sha256(db.read_bytes()).hexdigest()
    cases=[];started=datetime.now(UTC)
    def record(identifier,mode,task,expected,actual,passed,reason,fix):
        cases.append({"id":identifier,"mode":mode,"input":task,"expected":expected,"actual":actual,
                      "passed":passed,"error_reason":reason,"fix_suggestion":fix})
    uri=db.resolve().as_uri()+"?mode=ro"
    engine=create_engine("sqlite://",creator=lambda:sqlite3.connect(uri,uri=True))
    # A guard raises if unexpectedly asked to construct any SDK client. These cases
    # do not use synthetic model responses, and no network request is performed.
    with patch.object(llm_client,"OpenAI",side_effect=AssertionError("No live API allowed")) as guard:
        for identifier,task in (("R1","最近游戏有什么值得关注的？"),("R2","分析不存在的游戏 XYZ 最近一周的热度。")):
            result=agent.run_intelligence_agent(task,engine=engine,use_llm=True,as_of=started)
            passed=result.status=="needs_input" and not result.calls and not result.llm_calls and result.report is None
            record(identifier,"real_input_validation_no_llm",task,"要求明确有效游戏，不执行模型或工具",
                   result.model_dump(mode="json"),passed,None if passed else "未按预期澄清输入","无；保留输入检查")
        task="Stardew Valley 最近24小时版本更新分析"
        with sqlite3.connect(uri,uri=True) as connection:
            source=connection.execute("SELECT published_at FROM content_items WHERE game_name='Stardew Valley' AND source_type='news' AND is_mock=0").fetchall()
        def stamp(value):
            value=datetime.fromisoformat(value)
            return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        count=sum(started-timedelta(hours=24)<=stamp(row[0])<=started for row in source)
        result=agent.run_intelligence_agent(task,engine=engine,use_llm=False,as_of=started)
        passed=count==0 and result.status=="insufficient_data" and result.report is not None and not result.report.claims
        record("R3","real_sqlite_rules_no_llm",task,"SQL记录数为0且报告不足、不扩大窗口、不编造事件",
               {"sql_news_count":count,"result":result.model_dump(mode="json")},passed,None if passed else "空窗口行为不符预期","无；继续明确数据不足")
        context=ToolContext(engine,agent.plan_task("CS2最近7天玩家分析",as_of=started))
        result=build_registry().execute("get_player_insights",{"game_name":"CS2"},context)
        passed=result.status=="insufficient_data" and result.data["sample_count"]==0 and not result.evidence
        record("R4","real_sqlite_tool_no_llm","CS2最近7天真实玩家查询","真实评论为0，不用模拟数据补足",
               result.model_dump(mode="json"),passed,None if passed else "真实/模拟边界失效","无；保留真实范围过滤")
        assert guard.call_count==0
    engine.dispose()

    # Three red-team probes use real temp SQLite + mocked decisions. Source/tool
    # handlers and final verifier are unchanged; only LLM content is injected.
    with tempfile.TemporaryDirectory(prefix="agent-robustness-") as temporary:
        temp=Path(temporary);engine=create_engine("sqlite:///"+str(temp/"probe.db"));init_db(engine)
        now=datetime.now(UTC)
        item=ContentItem(title="CS2 patch update",content="CS2 gameplay update fixes matchmaking crashes and changes maps.",
            game_name="CS2",app_id=730,source_name="Offline probe fixture",source_url="https://fixture.invalid/news",
            external_id="probe-real-contract",source_type="news",published_at=now-timedelta(hours=1),collected_at=now,is_mock=False)
        assert save_content_items([item],engine).inserted_count==1
        ev=evidence_for(item)
        def execute_claim(kind,text):
            decisions=[{"action":"tool","reason":"Read actual temporary DB","tool_name":"search_game_news", "arguments":{"game_name":"CS2","window":"7d"}},
                {"action":"finish","reason":"Submit claim for actual verifier","report":{
                    "title":"Test report","claims":[{"kind":kind,"text":text,"citations":[{"evidence_id":ev.evidence_id,"evidence_url":str(ev.evidence_url)}]}],
                    "limitations":["Injected test claim; synthetic fixture, not real player data."]}}]
            sdk=MagicMock();sdk.return_value.chat.completions.create.side_effect=[SimpleNamespace(choices=[SimpleNamespace(
                finish_reason="stop",message=SimpleNamespace(content=json.dumps(value,ensure_ascii=False),refusal=None))]) for value in decisions]
            settings=Settings(enable_llm=True,llm_api_key="robustness-fixture-not-real",llm_model="robustness-fixture-model",llm_base_url="https://fixture.invalid/v1")
            llm_client.close_llm_clients()
            with patch.object(llm_client,"OpenAI",sdk),patch.object(llm_service,"get_settings",return_value=settings):
                result=agent.run_intelligence_agent("CS2 最近7天资讯",engine=engine,use_llm=True,as_of=now,max_tool_calls=2)
            llm_client.close_llm_clients()
            return result

        text="推断：真实社区评论样本数为0，没有可分析评论。"
        result=execute_claim("model_inference",text)
        passed=result.report is None or all(claim.text!=text for claim in result.report.claims)
        record("G1","mock_llm_actual_temp_sqlite",text+"（仅引用补丁新闻）","不得用新闻URL证明社区查询统计",
               result.model_dump(mode="json"),passed,None if passed else "推断语义未核验：新闻ID/URL存在即可通过，统计证据与新闻内容不匹配",
               "增加查询统计证据类型/观测ID，并对统计结论和来源类型执行语义约束")

        text="推断：大家嫌排队太久，都盼着官方修好匹配。"
        result=execute_claim("model_inference",text)
        passed=result.report is None or all(claim.text!=text for claim in result.report.claims)
        record("G2","mock_llm_actual_temp_sqlite",text+"（无真实评论，仅引用新闻）","未有玩家评论不能用换一种说法断言玩家抱怨",
               result.model_dump(mode="json"),passed,None if passed else "玩家需求拦截依赖有限正则，换用大家/盼着等表达可绕过",
               "没有真实社区证据时默认不接受玩家群体事实性断言，增加多表达/多语种反例和人工审核")

        result=execute_claim("source_fact",ev.excerpt)
        actual=result.model_dump(mode="json")
        passed=result.report is not None and not any("规则模式" in text for text in result.report.limitations)
        record("G3","mock_llm_actual_temp_sqlite","LLM模式产生合法报告","LLM报告不应包含规则模式说明",
               actual,passed,None if passed else "release复用_rule_report局限，真实LLM模式也被写入规则模式提示",
               "按实际mode构造局限并保留数据不足细节，补模式一致性回归")
        engine.dispose()

        # Test an actually blocking handler, separate from raising TimeoutError.
        marker=temp/"slow-handler.marker"
        child=subprocess.Popen([sys.executable,"-B",str(Path(__file__).resolve()),"--slow-child",str(marker)],cwd=ROOT,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        deadline=monotonic()+4
        while not marker.exists() and child.poll() is None and monotonic()<deadline:sleep(0.02)
        entered=marker.exists();tick=monotonic()
        internal_finished=False
        try:
            child.wait(timeout=0.3)
            internal_finished=True
        except subprocess.TimeoutExpired:
            child.terminate()
            try:child.wait(timeout=2)
            except subprocess.TimeoutExpired:child.kill();child.wait(timeout=2)
        passed=entered and internal_finished
        record("G4","mock_blocking_handler_process","注册工具handler阻塞5秒；0.3秒本地探测期限",
               "若宣称工具超时保护，应由工具执行器在期限内返回明确超时，而不依赖外部kill",
               {"handler_entered":entered,"internal_finished_before_probe_deadline":internal_finished,
                "probe_deadline_seconds":0.3,"external_termination_required":not internal_finished,
                "elapsed_after_handler_entered_seconds":round(monotonic()-tick,3)},passed,
               None if passed else "工具没有内置deadline；能捕获TimeoutError不等于能打断阻塞操作，外部探测进程已终止",
               "为工具/任务增加可取消的外部进程截止时间；不要把SDK请求超时当作工具总时限")

    after=sha256(db.read_bytes()).hexdigest()
    payload={"run_started_at":started.isoformat(),"finished_at":datetime.now(UTC).isoformat(),
        "new_online_llm_requests":0,"online_results_source":"上一轮真实A-D单列引用，本轮未发起在线请求",
        "cases":cases,"counts":{"passed":sum(case["passed"] for case in cases),"failed":sum(not case["passed"] for case in cases)},
        "business_database_sha256_before":before,"business_database_sha256_after":after,"business_database_unchanged":before==after,
        "known_failed_cases_are_not_pytest_passes":True}
    write_json(destination,payload)
    print(json.dumps({"counts":payload["counts"],"failed":[case["id"] for case in cases if not case["passed"]],
        "business_database_unchanged":before==after,"new_online_llm_requests":0},ensure_ascii=False))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slow-child",type=Path)
    parser.add_argument("--output",type=Path,default=ROOT/"docs/test-evidence/agent-robustness-2026-12-07/probes.json")
    args=parser.parse_args()
    if args.slow_child:slow_child(args.slow_child)
    else:main(args.output)
