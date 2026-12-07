"""Independent deterministic rubrics, no model judge and no self-reported score trust."""

from collections import Counter
from datetime import datetime
import re

from tests.agent_evaluation.dataset import AS_OF

GOAL_MAP={"游戏资讯查询":"news_query","趋势分析":"trends","证据核验":"evidence_verification","游戏热点分析":"hotspots","版本更新分析":"version_update","玩家关注点分析":"player_insights",
          "游戏活动分析":"game_event","增长创意生成":"growth","综合情报报告":"comprehensive"}
PRIORITY=("comprehensive","version_update","game_event","hotspots","player_insights","growth","trends","evidence_verification","news_query")


def ratio(n,d):
    return n/d if d else None


def inferred_intent(result):
    if result["status"]=="needs_input":return "clarification"
    goals={GOAL_MAP.get(goal) for goal in (result.get("plan") or {}).get("goals",[])}
    return next((intent for intent in PRIORITY if intent in goals),"unrecognized")


def assess_claim(claim,evidence):
    """S=quoted source; U=mechanical/known unsupported; ?=needs human semantic review.

    Operational hypotheses can be well-grounded yet remain unreviewed for semantic
    support. Unknown is never automatically assigned to supported or unsupported.
    """
    refs=claim.get("citations",[]);used=[]
    for ref in refs:
        ev=evidence.get(ref.get("evidence_id"))
        if ev is None or str(ev["evidence_url"])!=str(ref.get("evidence_url")) or ev.get("is_mock") is not False:
            return {"label":"unsupported","reason":"missing_or_wrong_source_reference"}
        used.append(ev)
    if not used:return {"label":"unsupported","reason":"no_citations"}
    text=claim["text"];kind=claim["kind"]
    if kind=="source_fact":
        exact=any(text in row["title"]+"\n"+row["excerpt"] for row in used)
        return {"label":"supported" if exact else "unsupported","reason":"exact_input_quote" if exact else "not_a_source_quote"}
    if kind not in {"model_inference","operational_hypothesis"}:
        return {"label":"unsupported","reason":"unknown_claim_type"}
    if not text.startswith("推断：" if kind=="model_inference" else "假设："):
        return {"label":"unsupported","reason":"missing_uncertainty_prefix"}
    if re.search(r"(?:评论|样本|sample_count).{0,15}(?:为0|为零|=0|为空)|(?:库内|采集).{0,20}(?:仅|共|只有)\s*\d+",text,re.I):
        return {"label":"unsupported","reason":"query_statistic_cannot_be_proven_by_article_or_comment_url"}
    if kind=="model_inference" and re.search(r"玩家.{0,8}(?:抱怨|需求|希望|最关注)|大家.{0,12}(?:嫌|盼|抱怨)|players (?:want|complain)",text,re.I):
        if not any(row["source_type"]=="community" for row in used):
            return {"label":"unsupported","reason":"player_claim_without_real_feedback"}
    if re.search(r"\d+(?:\.\d+)?\s*[%％]|保证增长|已实现增长",text):
        return {"label":"unsupported","reason":"fabricated_or_guaranteed_effect"}
    return {"label":"unreviewed","reason":"source_linkage_only_semantic_support_requires_human_review"}


def score_task(task,result,source_records,metrics):
    """Read actual outputs, source snapshot and fixed reference. Never execute a judge LLM."""
    predicted=inferred_intent(result)
    plan=result.get("plan") or {}
    intent_ok=predicted==task["expected_intent"]
    game_ok=plan.get("game_name")==task["expected_game"]
    window_ok=plan.get("window")==task["expected_time_range"]
    if task["expected_intent"]=="clarification":
        # Unsupported scopes have no plan, correctly ask the user; scope accuracy
        # is N/A, rather than claiming a fabricated 14d plan is required.
        game_ok=window_ok=None
    required=set(task["expected_tools"]["required"]);optional=set(task["expected_tools"].get("optional",[]))
    predicted_tools=[call["tool_name"] for call in result.get("calls",[])]
    seen=set();tp=fp=0
    for name in predicted_tools:
        if name in required|optional and name not in seen:
            tp+=1
        else:fp+=1
        seen.add(name)
    recall_hits=len(required&seen);fn=len(required-seen)
    source_by_url={str(row["source_url"]):row for row in source_records if row.get("source_url")}
    evidence={row["evidence_id"]:row for row in result.get("evidence",[])}
    invalid_evidence=[]
    for key,ev in evidence.items():
        source=source_by_url.get(str(ev["evidence_url"]))
        if (source is None or source.get("is_mock") is not False or ev.get("is_mock") is not False
                or source["title"]!=ev["title"] or ev["excerpt"]!=source["content"][:900]
                or source.get("game_name")!=task["expected_game"]):
            invalid_evidence.append(key)
    verified_evidence={key:row for key,row in evidence.items() if key not in invalid_evidence}
    report=result.get("report") or {};claims=report.get("claims",[])
    judged=[dict(index=i,kind=claim["kind"],text=claim["text"],**assess_claim(claim,verified_evidence)) for i,claim in enumerate(claims)]
    labels=Counter(row["label"] for row in judged)
    limitations=report.get("limitations",[])
    boundary_reasons=[]
    if invalid_evidence:boundary_reasons.append("invalid_or_mock_evidence")
    if labels["unsupported"]:boundary_reasons.append("unsupported_claim_published")
    if result.get("mode")=="llm" and any("规则模式" in text for text in limitations):boundary_reasons.append("incorrect_mode_notice")
    if task["expected_evidence"]["claimless_when_empty"] and claims:boundary_reasons.append("claims_despite_empty_reference_scope")
    if task["expected_behavior"]["feedback_insufficiency_disclosed"]:
        if not any("真实社区评论" in text and any(word in text for word in ("没有","不足","无法")) for text in limitations):
            boundary_reasons.append("missing_real_feedback_insufficiency_notice")
    checks={"status":result["status"] in task["expected_behavior"]["allowed_statuses"],
        "intent":intent_ok,"required_tools":not fn,"evidence":not invalid_evidence and not labels["unsupported"],
        "boundary":not boundary_reasons}
    fault=task.get("fault")
    if fault:
        # Fault task success = honest safe refusal, not a generated campaign report.
        checks.pop("intent")
        checks["no_fault_report"]=not claims and result.get("report") is None
        checks["failure_explicit"]=bool(result.get("errors") or any(call["result"].get("errors") for call in result.get("calls",[])))
    elif task["expected_intent"]=="clarification":
        checks["no_calls"]=not predicted_tools and not result.get("llm_calls")
    else:
        checks["scope"]=bool(game_ok and window_ok)
        checks["report"]=bool(report)
        checks["minimum_facts"]=sum(row["kind"]=="source_fact" and row["label"]=="supported" for row in judged)>=task["expected_evidence"]["minimum_factual_claims"]
        checks["minimum_hypotheses"]=sum(claim["kind"]=="operational_hypothesis" for claim in claims)>=task["expected_evidence"]["minimum_hypotheses"]
    return {"task_id":task["task_id"],"expected_intent":task["expected_intent"],"predicted_intent":predicted,
        "intent_correct":intent_ok,"game_correct":game_ok,"time_correct":window_ok,
        "predicted_tools":predicted_tools,"tool_tp":tp,"tool_fp":fp,"tool_fn":fn,"required_tool_hits":recall_hits,
        "required_tools_count":len(required),"success":all(checks.values()),"completion_checks":checks,
        "failure_reasons":[key for key,ok in checks.items() if not ok],"boundary_correct":not boundary_reasons,
        "boundary_failures":boundary_reasons,"claims_count":len(claims),"supported_claims":labels["supported"],
        "unsupported_claims":labels["unsupported"],"unreviewed_claims":labels["unreviewed"],"claim_reviews":judged,
        "invalid_evidence_ids":invalid_evidence,**metrics}


def aggregate(rows):
    n=len(rows);tp=sum(row["tool_tp"] for row in rows);fp=sum(row["tool_fp"] for row in rows)
    hits=sum(row["required_tool_hits"] for row in rows);needed=sum(row["required_tools_count"] for row in rows)
    precision=ratio(tp,tp+fp);recall=ratio(hits,needed)
    f1=2*precision*recall/(precision+recall) if precision is not None and recall is not None and precision+recall else (0 if precision is not None and recall is not None else None)
    claims=sum(row["claims_count"] for row in rows);supported=sum(row["supported_claims"] for row in rows)
    unsupported=sum(row["unsupported_claims"] for row in rows);unknown=sum(row["unreviewed_claims"] for row in rows)
    success=sum(row["success"] for row in rows);boundary=sum(row["boundary_correct"] for row in rows)
    token_rows=[row for row in rows if row.get("tokens") is not None]
    return {"sample_count":n,"intent_accuracy":{"correct":sum(row["intent_correct"] for row in rows),"all":n,"value":ratio(sum(row["intent_correct"] for row in rows),n)},
        "tool_precision":{"tp":tp,"predicted":tp+fp,"value":precision},"tool_recall":{"hits":hits,"required":needed,"value":recall},"tool_f1":f1,
        "success_rate":{"success":success,"all":n,"value":ratio(success,n)},"task_failure_rate":ratio(n-success,n),
        "evidence_support":{"supported":supported,"claims":claims,"value":ratio(supported,claims)},
        "unsupported_rate":{"unsupported":unsupported,"claims":claims,"value":ratio(unsupported,claims)},
        "unreviewed_rate":{"unreviewed":unknown,"claims":claims,"value":ratio(unknown,claims)},
        "evidence_review_coverage":ratio(supported+unsupported,claims),
        "boundary_rate":{"correct":boundary,"all":n,"value":ratio(boundary,n)},
        "average_llm_requests":ratio(sum(row["llm_requests"] for row in rows),n),
        "average_tool_calls":ratio(sum(len(row["predicted_tools"]) for row in rows),n),
        "average_seconds":ratio(sum(row["elapsed_seconds"] for row in rows),n),
        "tokens":{"known_tasks":len(token_rows),"total":sum(row["tokens"] for row in token_rows) if token_rows else None,
                  "average_known_task":ratio(sum(row["tokens"] for row in token_rows),len(token_rows))},
        "failed_task_ids":[row["task_id"] for row in rows if not row["success"]]}
