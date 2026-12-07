"""Compare preserved runs without changing gold labels or dropping failed cases."""

import argparse
import json
from pathlib import Path

from tests.agent_evaluation.dataset import TASKS, dataset_hash
from tests.agent_evaluation.run import write
from tests.agent_evaluation.scoring import aggregate, score_task
from tests.agent_evaluation.fixtures import corpus


def compare(before, after):
    result = {"dataset_sha256": dataset_hash(), "modes": {}}
    for mode in ("rules", "mock"):
        roots = [before/mode, after/mode]
        manifests = [json.loads((root/"manifest.json").read_text()) for root in roots]
        assert all(row["dataset_sha256"] == dataset_hash() for row in manifests), "Gold dataset changed"
        before_rows = {path.stem:json.loads(path.read_text()) for path in (roots[0]/"scores").glob("T*.json")}
        after_rows = {path.stem:json.loads(path.read_text()) for path in (roots[1]/"scores").glob("T*.json")}
        assert before_rows.keys() == after_rows.keys(), "Different sample denominator"
        # The only scorer migration is a name adapter for the three added goals.
        # Re-score every old trace and prove it leaves all old measured fields
        # unchanged; comparison cannot improve by changing the grading rules.
        checked = []
        for task in TASKS:
            identifier=task["task_id"]
            if identifier not in before_rows:
                continue
            raw=json.loads((roots[0]/"traces"/f"{identifier}.json").read_text())
            metrics={name:before_rows[identifier][name] for name in ("llm_requests", "elapsed_seconds", "tokens")}
            rescored=score_task(task,raw["actual_agent_result"],
                [row.model_dump(mode="json") for row in corpus(task["fixture_profile"])],metrics)
            assert rescored == before_rows[identifier], f"Baseline grading changed for {mode}/{identifier}"
            checked.append(identifier)
        per_task=[]
        for task in TASKS:
            identifier=task["task_id"]
            a,b=before_rows.get(identifier),after_rows.get(identifier)
            if a is None:
                per_task.append({"task_id":identifier,"applicable":False,"reason":"LLM fault injection not applicable in rule mode"})
                continue
            fields=("success","predicted_intent","predicted_tools","failure_reasons","boundary_failures",
                    "claims_count","supported_claims","unsupported_claims","unreviewed_claims","llm_requests","elapsed_seconds")
            per_task.append({"task_id":identifier,"applicable":True,
                "before":{name:a[name] for name in fields},"after":{name:b[name] for name in fields}})
        result["modes"][mode]={"before":aggregate(list(before_rows.values())),
            "after":aggregate(list(after_rows.values())),"baseline_rescore_identical":checked,"per_task":per_task}
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before",type=Path,required=True)
    parser.add_argument("--after",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    write(args.output,compare(args.before,args.after))


if __name__ == "__main__":
    main()
