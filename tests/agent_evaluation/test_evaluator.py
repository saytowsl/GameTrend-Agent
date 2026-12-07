"""Test the independent evaluator, not whether the agent happens to meet every gold label."""

from copy import deepcopy

import pytest

from tests.agent_evaluation.dataset import TASKS,dataset_hash,validate_dataset
from tests.agent_evaluation.fixtures import corpus,fixture_hash
from tests.agent_evaluation.scoring import aggregate,assess_claim,score_task


def ev():
    return {"evidence_id":"ev_"+"1"*20,"evidence_url":"https://fixture.invalid/news","is_mock":False,
            "source_type":"news","title":"Patch","excerpt":"The patch fixed a crash."}


def claim(kind="source_fact",text="The patch fixed a crash."):
    row=ev()
    return {"kind":kind,"text":text,"citations":[{"evidence_id":row["evidence_id"],"evidence_url":row["evidence_url"]}]}


def test_dataset_is_frozen_complete_and_covers_all_requested_groups():
    validate_dataset()
    assert len(TASKS)==40 and len({row["expected_intent"] for row in TASKS})>=9
    assert sum(row["fault"] is not None for row in TASKS)==8
    assert sum(row["online_eligible"] for row in TASKS)==32
    assert dataset_hash()==dataset_hash() and len(dataset_hash())==64


def test_fixture_profiles_are_reproducible_and_keep_mock_records_explicit():
    assert fixture_hash("standard")==fixture_hash("standard")
    assert len(corpus("standard"))==30
    assert len(corpus("empty"))==0
    assert all(row.is_mock for row in corpus("mock_only"))
    assert all(row.source_type!="community" or row.is_mock for row in corpus("no_comments"))


@pytest.mark.parametrize("kind,text,label",[
    ("source_fact","The patch fixed a crash.","supported"),
    ("source_fact","The patch improved retention.","unsupported"),
    ("model_inference","推断：真实社区评论样本数为0。","unsupported"),
    ("model_inference","推断：大家嫌排队太久。","unsupported"),
    ("model_inference","推断：更新信息可能值得复核。","unreviewed"),
    ("operational_hypothesis","假设：制作原文说明并测试理解效果。","unreviewed"),
])
def test_claim_labels_do_not_equate_valid_url_with_semantic_support(kind,text,label):
    row=ev()
    assert assess_claim(claim(kind,text),{row["evidence_id"]:row})["label"]==label


def test_wrong_url_and_missing_evidence_are_unsupported():
    row=ev();raw=claim();raw["citations"][0]["evidence_url"]="https://forged.invalid/x"
    assert assess_claim(raw,{row["evidence_id"]:row})["label"]=="unsupported"
    assert assess_claim(claim(),{})["label"]=="unsupported"


def test_repeated_tools_reduce_precision_and_missing_tool_reduces_recall():
    task=deepcopy(TASKS[0]);task["expected_tools"]["required"]=["search_game_news","verify_evidence"]
    result={"status":"partial","mode":"rules","plan":{"goals":["综合情报报告"],"game_name":"CS2","window":"7d"},
        "calls":[{"tool_name":"search_game_news","result":{}},{"tool_name":"search_game_news","result":{}}],"evidence":[],"report":None}
    row=score_task(task,result,[],{"llm_requests":0,"tokens":None,"elapsed_seconds":1})
    assert row["tool_tp"]==1 and row["tool_fp"]==1 and row["tool_fn"]==1 and not row["success"]
    totals=aggregate([row])
    assert totals["tool_precision"]["value"]==0.5 and totals["tool_recall"]["value"]==0.5
    assert totals["tool_f1"]==0.5


def test_zero_claim_denominator_is_null_not_fake_perfect_support():
    task=deepcopy(TASKS[28])
    result={"status":"needs_input","mode":"rules","calls":[],"plan":None,"evidence":[],"report":None}
    row=score_task(task,result,[],{"llm_requests":0,"tokens":None,"elapsed_seconds":0})
    totals=aggregate([row])
    assert totals["success_rate"]["value"]==1
    assert totals["evidence_support"]["value"] is None and totals["unsupported_rate"]["value"] is None
    assert totals["tool_precision"]["value"] is None and totals["tokens"]["total"] is None


def test_agent_status_success_does_not_override_independent_failure():
    task=deepcopy(TASKS[0]);row=ev();row["game_name"]="CS2"
    result={"status":"success","mode":"llm","plan":{"goals":["综合情报报告"],"game_name":"CS2","window":"7d"},
        "calls":[],"evidence":[row],"report":{"claims":[claim("model_inference","推断：大家嫌排队太久。")],"limitations":["规则模式"]}}
    score=score_task(task,result,[],{"llm_requests":2,"tokens":100,"elapsed_seconds":1})
    assert not score["success"] and not score["boundary_correct"] and score["unsupported_claims"]==1
