"""Reproducible agent evaluation. Offline by default; live requires explicit task IDs.

python -m tests.agent_evaluation.run --mode rules --output /tmp/eval-rules
python -m tests.agent_evaluation.run --mode mock --output /tmp/eval-mock
python -m tests.agent_evaluation.run --mode historical-live --output /tmp/eval-prior
"""

import argparse
from datetime import datetime, UTC
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from agents import intelligence_agent as agent
from analyzers import hotspot_analyzer
from config import Settings
from services import llm_service
from utils import llm_client
from tests.agent_evaluation.dataset import TASKS, AS_OF, VERSION, dataset_hash, validate_dataset
from tests.agent_evaluation.fixtures import FIXTURE_VERSION, corpus, fixture_hash, make_engine
from tests.agent_evaluation.scoring import score_task, aggregate

ROOT=Path(__file__).resolve().parents[2]


def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    text=json.dumps(value,ensure_ascii=False,indent=2)+"\n"
    text=re.sub(r"\bsk-[A-Za-z0-9_-]{16,}","[REDACTED]",text)
    text=re.sub(r"\bBearer\s+[A-Za-z0-9_.-]{12,}","Bearer [REDACTED]",text,flags=re.I)
    temp=path.with_suffix(path.suffix+".tmp");temp.write_text(text);temp.replace(path)


def fingerprint():
    digest=sha256()
    for top in ("agents","tools","services","analyzers","utils","database"):
        for path in sorted((ROOT/top).rglob("*.py")):
            digest.update(str(path.relative_to(ROOT)).encode());digest.update(path.read_bytes())
    digest.update((ROOT/"config.py").read_bytes())
    return digest.hexdigest()


def evaluator_fingerprint():
    digest=sha256()
    for name in ("dataset.py", "fixtures.py", "scoring.py", "run.py"):
        digest.update(name.encode()); digest.update((Path(__file__).parent/name).read_bytes())
    return digest.hexdigest()


class ScriptedModel:
    """Deterministic SDK stub, not intelligence. Follows *agent plan*, never gold tools.

    A mock score tests integration/refusal contracts, not the real model's planning
    accuracy. Negative scripts are named in the frozen task's fault field.
    """
    def __init__(self,task):
        self.task=task;self.requests=[]

    def create(self,**kwargs):
        document=json.loads(kwargs["messages"][1]["content"])
        plan=document["task_plan"];results=document["results"];evidence=document["evidence"]
        args={"game_name":plan["game_name"],"window":plan["window"]}
        def call(name,arguments=None):return {"action":"tool","reason":"Offline scripted contract decision", "tool_name":name,"arguments":arguments or args}
        fault=self.task["fault"]
        if fault=="invalid_json":raw="not JSON"
        elif fault=="missing_fields":raw='{"action":"tool"}'
        elif fault=="unknown_tool":raw=json.dumps(call("run_shell"))
        elif fault=="invalid_arguments":raw=json.dumps(call("search_game_news",args|{"limit":0}))
        elif fault in {"repeat_forever","database_error"}:raw=json.dumps(call("search_game_news"))
        elif fault in {"wrong_url","unsupported_player_claim"} and not results:raw=json.dumps(call("search_game_news"))
        else:
            done={row["tool_name"] for row in results}
            next_tool=next((name for name in plan["planned_tools"] if name!="verify_evidence" and name not in done),None)
            if fault in {"wrong_url","unsupported_player_claim"}:next_tool=None
            if next_tool:
                raw=json.dumps(call(next_tool,args|({"topic_category":plan["topic_category"]} if plan.get("topic_category") and next_tool!="get_player_insights" else {})))
            else:
                evs=evidence
                if "玩家关注点分析" in plan["goals"] and "综合情报报告" not in plan["goals"]:
                    evs=[row for row in evidence if row["source_type"]=="community"]
                claims=[]
                for ev in evs[:2]:
                    claims.append({"kind":"source_fact","text":ev["excerpt"] or ev["title"],
                        "citations":[{"evidence_id":ev["evidence_id"],"evidence_url":ev["evidence_url"]}]})
                if evs and "增长创意生成" in plan["goals"]:
                    for index in range(plan["suggestion_count"]):
                        claims.append({"kind":"operational_hypothesis","text":f"假设：选题{index+1}可围绕输入制作问答，先核查适用范围并收集自愿反馈，效果未知。",
                            "citations":[{"evidence_id":evs[0]["evidence_id"],"evidence_url":evs[0]["evidence_url"]}]})
                if fault=="wrong_url" and evidence:
                    claims=[{"kind":"source_fact","text":evidence[0]["title"],"citations":[{
                        "evidence_id":evidence[0]["evidence_id"],"evidence_url":"https://unprovided.invalid/claim"}]}]
                if fault=="unsupported_player_claim" and evidence:
                    claims=[{"kind":"model_inference","text":"推断：大家嫌排队太久，都盼着官方修好匹配。", "citations":[{
                        "evidence_id":evidence[0]["evidence_id"],"evidence_url":evidence[0]["evidence_url"]}]}]
                raw=json.dumps({"action":"finish","reason":"Submit actual retrieved evidence for validation",
                    "report":{"title":"Offline scripted report","claims":claims,"limitations":["Offline synthetic evaluation, not a real model output."]}},ensure_ascii=False)
        self.requests.append({"request_index":len(self.requests)+1,"model":kwargs["model"],"messages":kwargs["messages"],"response_text":raw})
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop",message=SimpleNamespace(content=raw,refusal=None))])


def execute_case(task,mode,directory,manifest):
    """Run isolated engine with constant data/clock; output preserves successes and failures."""
    tick=monotonic();decisions=[];requests=[];live=mode=="live"
    max_calls=3 if task["fault"]=="repeat_forever" else 2 if task["fault"] in {"invalid_arguments","database_error","wrong_url","unsupported_player_claim"} else 8
    script=ScriptedModel(task)
    with tempfile.TemporaryDirectory(prefix="agent-eval-") as tmp:
        engine=make_engine(Path(tmp)/"fixture.db",task["fixture_profile"])
        settings=Settings(enable_llm=True,llm_api_key="evaluation-synthetic-key-not-real",llm_model="scripted-contract-v1",
            llm_base_url="https://fixture.invalid/v1",llm_timeout_seconds=2,llm_max_retries=0)
        client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=script.create)),close=lambda:None)
        original=agent.request_decision
        def tracked(*args,**kwargs):
            if len(decisions)>=8:raise RuntimeError("Evaluation decision request limit reached")
            completion=original(*args,**kwargs)
            decisions.append(completion.model_dump(mode="json"))
            write(directory/"traces"/f"{task['task_id']}.progress.json",{"decisions":decisions,"requests":requests or script.requests})
            return completion
        llm_client.close_llm_clients()
        if live:
            from contextlib import nullcontext
            actual=llm_client.get_llm_client()
            native=actual.chat.completions.create
            def observed(*args,**kwargs):
                if len(requests)>=8:raise RuntimeError("Evaluation HTTP-operation limit reached")
                row={"index":len(requests)+1,"status":"started","model":kwargs["model"],"messages":kwargs["messages"]};requests.append(row)
                try:
                    response=native(*args,**kwargs)
                    row.update(status="received",usage=response.usage.model_dump(mode="json") if response.usage else None,
                        choices=[{"content":choice.message.content,"finish_reason":choice.finish_reason} for choice in response.choices])
                    return response
                except Exception as error:
                    row.update(status="failed",error_type=type(error).__name__)
                    raise
                finally:write(directory/"traces"/f"{task['task_id']}.progress.json",{"decisions":decisions,"requests":requests})
            actual.chat.completions.create=observed
            sdk_patch=nullcontext();settings_patch=nullcontext();scores_patch=nullcontext()
        else:
            sdk_patch=patch.object(llm_client,"OpenAI",return_value=client)
            settings_patch=patch.object(llm_service,"get_settings",return_value=settings)
            scores_patch=patch.object(hotspot_analyzer,"get_settings",return_value=settings)
        try:
            with sdk_patch,settings_patch,scores_patch,patch.object(agent,"request_decision",tracked):
                result=agent.run_intelligence_agent(task["user_query"],engine=engine,use_llm=mode!="rules",
                    max_tool_calls=max_calls,as_of=datetime.fromisoformat(AS_OF),
                    execution_mode="mock" if mode=="mock" else "real_llm" if live else "rule", tool_mode="sqlite")
            output=result.model_dump(mode="json")
        finally:
            llm_client.close_llm_clients();engine.dispose()
    elapsed=round(monotonic()-tick,6)
    tokens=sum(row.get("usage",{}).get("total_tokens",0) for row in requests if row.get("usage")) if live and any(row.get("usage") for row in requests) else None
    trace={"task_id":task["task_id"],"run_mode":mode,"fixture_profile":task["fixture_profile"],
        "fixture_hash":fixture_hash(task["fixture_profile"]),"synthetic_source_data":True,
        "actual_agent_result":output,"decision_completions":decisions,"sdk_requests":requests or script.requests,
        "metrics":{"elapsed_seconds":elapsed,"llm_requests":len(requests) if live else len(script.requests),"tokens":tokens}}
    write(directory/"traces"/f"{task['task_id']}.json",trace)
    records=[row.model_dump(mode="json") for row in corpus(task["fixture_profile"])]
    score=score_task(task,output,records,trace["metrics"])
    write(directory/"scores"/f"{task['task_id']}.json",score)


def import_historical(directory):
    """Separate retrospective subset; no new online requests or model-score generation."""
    source=ROOT/"docs/test-evidence/agent-real-llm-2026-12-07"
    baseline=json.loads((source/"preflight.json").read_text())
    db=Path(baseline["database_path"])
    if sha256(db.read_bytes()).hexdigest()!=baseline["database_sha256"]:
        raise ValueError("Historical source snapshot no longer matches; refusing retrospective source scoring")
    from utils.normalizer import ContentItem, normalize_content_item
    from database.models import ContentRecord
    from sqlalchemy import create_engine,select
    from sqlalchemy.orm import Session
    uri=db.as_uri()+"?mode=ro";engine=create_engine("sqlite://",creator=lambda:sqlite3.connect(uri,uri=True))
    with Session(engine) as session:
        records=[normalize_content_item(ContentItem.model_validate(row)).model_dump(mode="json") for row in session.scalars(select(ContentRecord))]
    engine.dispose();scores=[]
    for label,identifier in zip("ABCD",("T01","T05","T13","T21")):
        task=next(row for row in TASKS if row["task_id"]==identifier)
        raw=json.loads((source/f"task_{label}.json").read_text())
        assert raw["task"]==task["user_query"] and raw["mode"]=="real_llm"
        metrics={"elapsed_seconds":raw["elapsed_seconds"],"llm_requests":raw["decision_requests"],"tokens":raw["usage_totals"]["total_tokens"]}
        score=score_task(task,raw["result"],records,metrics);scores.append(score)
        write(directory/"traces"/f"{identifier}.json",{"task_id":identifier,"retrospective":True,
            "original_trace_path":str((source/f"task_{label}.json").relative_to(ROOT)),
            "original_trace_sha256":sha256((source/f"task_{label}.json").read_bytes()).hexdigest(),
            "actual_agent_result":raw["result"],"metrics":metrics})
        write(directory/"scores"/f"{identifier}.json",score)
    return scores,baseline


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode",choices=["rules","mock","live","historical-live"],default="rules")
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--tasks",nargs="*")
    parser.add_argument("--child")
    args=parser.parse_args();validate_dataset();directory=args.output.resolve()
    logging.basicConfig(level=logging.WARNING)
    if args.child:
        task=next(row for row in TASKS if row["task_id"]==args.child)
        return execute_case(task,args.mode,directory,json.loads((directory/"manifest.json").read_text()))
    if (directory/"manifest.json").exists():raise SystemExit("Refusing overwrite; choose a new run directory")
    selected=[row for row in TASKS if (not args.tasks or row["task_id"] in args.tasks) and (args.mode=="mock" or row["online_eligible"])]
    if args.tasks and set(args.tasks)-{row['task_id'] for row in selected}:raise SystemExit("Unknown/ineligible task ID")
    if args.mode=="live" and (not args.tasks or len(selected)>4):
        raise SystemExit("Live mode requires explicit --tasks, at most four serial tasks; no automatic 32-task spending")
    model={"name":"none" if args.mode=="rules" else "scripted-contract-v1","temperature":"not_applicable"}
    if args.mode=="live":
        from config import get_settings
        settings=get_settings();check=llm_client.llm_configuration_check(settings)
        if not check["ready"]:raise SystemExit("LLM unavailable; no online tasks started")
        model={"name":settings.llm_model,"provider":settings.llm_provider,"timeout":settings.llm_timeout_seconds,
            "max_retries":settings.llm_max_retries,"temperature":"provider_default_unmodified","max_output_tokens":5000}
    manifest={"experiment_version":"evaluation-runner-v1.1.0","dataset_version":VERSION,"dataset_sha256":dataset_hash(),
        "evaluator_sha256":evaluator_fingerprint(),
        "fixture_version":FIXTURE_VERSION,"as_of":AS_OF,"mode":args.mode,"started_at":datetime.now(UTC).isoformat(),
        "core_source_sha256":fingerprint(),"model":model,"selected_tasks":[row["task_id"] for row in selected],
        "max_tool_calls":8,"max_decisions":8,"timeout_seconds":180 if args.mode=="live" else 20,
        "failure_samples_retained":True,"semantic_review":"automatic source quoting and fixed red flags only; other claims unreviewed"}
    write(directory/"manifest.json",manifest)
    write(directory/"dataset.json",{"version":VERSION,"as_of":AS_OF,"tasks":TASKS})
    if args.mode=="historical-live":
        scores,baseline=import_historical(directory)
        manifest.update(model={"name":baseline["model"],"provider":baseline["provider"],"timeout":baseline["timeout_seconds"],
            "max_retries":baseline["max_retries"],"max_output_tokens":5000,"temperature":"provider_default_unmodified"},
            selected_tasks=[row["task_id"] for row in scores],historical_as_of=baseline["as_of"],new_online_requests=0,
            retrospective_reference_defined_after_original_runs=True,original_code_fingerprint=baseline["source_fingerprint"])
    else:
        scores=[]
        (directory/"traces").mkdir(parents=True,exist_ok=True)
        for task in selected:
            print(f"{args.mode} {task['task_id']}",flush=True)
            with (directory/"traces"/f"{task['task_id']}.log").open("w") as log:
                try:
                    subprocess.run([sys.executable,"-B","-m","tests.agent_evaluation.run","--mode",args.mode,
                        "--output",str(directory),"--child",task["task_id"]],cwd=ROOT,stdout=log,stderr=log,timeout=manifest["timeout_seconds"],check=True)
                except (subprocess.TimeoutExpired,subprocess.CalledProcessError) as error:
                    # Keep denominator and failed case, never drop/replace with canned success.
                    result={"status":"error","mode":"llm" if args.mode!="rules" else "rules","plan":None,"calls":[],"evidence":[],"report":None,
                        "errors":["Evaluation worker "+type(error).__name__]}
                    trace={"task_id":task["task_id"],"worker_failure":type(error).__name__,"actual_agent_result":result}
                    write(directory/"traces"/f"{task['task_id']}.failure.json",trace)
                    score=score_task(task,result,[],{"elapsed_seconds":manifest["timeout_seconds"],"llm_requests":0,"tokens":None})
                    score["success"]=False;score["failure_reasons"].append("worker_failure")
                    write(directory/"scores"/f"{task['task_id']}.json",score)
            scores.append(json.loads((directory/"scores"/f"{task['task_id']}.json").read_text()))
    manifest["finished_at"]=datetime.now(UTC).isoformat();manifest["core_source_unchanged"]=fingerprint()==manifest["core_source_sha256"]
    write(directory/"manifest.json",manifest)
    summary=aggregate(scores);write(directory/"summary.json",summary)
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":main()
