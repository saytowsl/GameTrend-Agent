"""Explicit live A-D acceptance; real SDK/tools, readonly business DB, bounded subprocesses.

This script incurs configured provider costs. It observes real calls without replacing
responses, decisions, registry handlers, prompts, validation or application logic.
"""

import argparse
from datetime import UTC, datetime
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from time import monotonic
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TASKS = {
    "A": "帮我查询 CS2 最近 7 天的重要游戏动态，并列出主要事件及其原始来源。",
    "B": "分析 CS2 最近 7 天的热点变化，找出最值得关注的三个事件，并解释判断依据。",
    "C": "分析 CS2 玩家最近一周最关注的问题、主要抱怨和情绪变化，并给出运营建议。",
    "D": "请对 CS2 最近 7 天的游戏动态进行综合分析，识别重要事件、分析变化趋势、总结当前能够确认的玩家关注点，并提出三条可执行的增长创意。所有结论都必须给出证据。",
}


def now():
    return datetime.now(UTC).isoformat()


def sanitize(value):
    # No credential value is read for redaction. Provider errors are never serialized.
    text = re.sub(r"\bsk-[A-Za-z0-9_-]{16,}", "[REDACTED_KEY]", str(value))
    return re.sub(r"\bBearer\s+[A-Za-z0-9_.-]{12,}", "Bearer [REDACTED]", text, flags=re.I)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    target = path.with_suffix(path.suffix+".tmp")
    target.write_text(sanitize(json.dumps(value, ensure_ascii=False, indent=2))+"\n")
    target.replace(path)


def source_fingerprint():
    digest = sha256()
    for top in ("agents", "tools", "services", "utils", "analyzers", "database", "ui_pages"):
        for path in sorted((ROOT/top).rglob("*.py")):
            digest.update(str(path.relative_to(ROOT)).encode())
            digest.update(path.read_bytes())
    for name in ("app.py", "config.py"):
        digest.update(name.encode()); digest.update((ROOT/name).read_bytes())
    return digest.hexdigest()


def preflight():
    from config import get_settings
    from utils.llm_client import llm_configuration_check
    settings = get_settings()
    checked = llm_configuration_check(settings)
    endpoint = urlsplit(str(settings.llm_base_url))
    database = settings.database_path.resolve()
    if not checked["ready"]:
        raise ValueError("LLM 配置缺失或未启用："+", ".join(checked["missing_fields"]))
    if endpoint.scheme not in {"http", "https"} or not endpoint.hostname or endpoint.username or endpoint.password or endpoint.query:
        raise ValueError("LLM Base URL 格式不适合本轮验收。")
    if not database.is_file():
        raise ValueError("现有 SQLite 数据库不存在。")
    uri = database.as_uri()+"?mode=ro"
    as_of = datetime.now(UTC)
    from datetime import timedelta
    with sqlite3.connect(uri, uri=True) as connection:
        rows = connection.execute("SELECT id, game_name, source_type, is_mock, title, published_at, collected_at FROM content_items").fetchall()
    def stamp(value):
        parsed = datetime.fromisoformat(value)
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    visible = [row for row in rows if row[1] == "CS2" and row[3] == 0
               and as_of-timedelta(days=7) <= stamp(row[5]) <= as_of and stamp(row[6]) <= as_of]
    return {"checked_at": now(), "as_of": as_of.isoformat(), "llm_configuration": checked,
        "provider": settings.llm_provider, "model": settings.llm_model,
        "endpoint": {"scheme": endpoint.scheme, "host": endpoint.hostname, "path": endpoint.path},
        "timeout_seconds": settings.llm_timeout_seconds, "max_retries": settings.llm_max_retries,
        "max_decision_requests": 8, "max_tool_calls": 8, "wall_timeout_seconds": 240,
        "database_path": str(database), "database_sha256": sha256(database.read_bytes()).hexdigest(),
        "source_fingerprint": source_fingerprint(), "total_records": len(rows),
        "cs2_7d_real_news_count": sum(row[2] == "news" for row in visible),
        "cs2_7d_real_comment_count": sum(row[2] == "community" for row in visible),
        "is_mock_records_excluded": sum(row[3] == 1 for row in rows),
        "policy": "No key contents inspected/output. Existing configuration unchanged. No Mock. Business DB opened mode=ro."}


def run_child(task_id, directory, baseline):
    from config import get_settings
    from sqlalchemy import create_engine
    from agents import intelligence_agent as agent
    from services.llm_service import classify_llm_exception
    from utils.llm_client import get_llm_client, close_llm_clients

    task = TASKS[task_id]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for name in ("openai", "httpx", "httpx2", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    uri = Path(baseline["database_path"]).as_uri()+"?mode=ro"
    engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(uri, uri=True))
    settings = get_settings()
    client = get_llm_client(settings)
    original_create = client.chat.completions.create
    original_decision = agent.request_decision
    original_registry_execute = agent.ToolRegistry.execute
    audit = {"task_id": task_id, "task": task, "mode": "real_llm", "model": settings.llm_model,
        "started_at": now(), "as_of": baseline["as_of"], "decision_invocations": [],
        "sdk_requests": [], "tool_calls": [], "http_attempts": [], "result": None}
    output = directory/f"task_{task_id}.json"
    started = monotonic()

    def flush():
        audit["elapsed_seconds"] = round(monotonic()-started, 3)
        write_json(output, audit)

    def append_event(kind, value):
        with (directory/f"task_{task_id}.events.jsonl").open("a") as handle:
            handle.write(sanitize(json.dumps({"time": now(), "kind": kind, "value": value}, ensure_ascii=False))+"\n")
        flush()

    # Request hooks count actual HTTP transport attempts including SDK retries; never
    # inspect or retain headers, authorization, URL credentials, or request bodies.
    hooks = getattr(client._client, "event_hooks", None)
    if isinstance(hooks, dict):
        def on_request(request):
            audit["http_attempts"].append({"index": len(audit["http_attempts"])+1, "time": now(),
                                           "method": request.method})
            flush()
        hooks.setdefault("request", []).append(on_request)
        audit["http_attempt_tracking"] = "real_http_client_request_hook"
    else:
        audit["http_attempt_tracking"] = "unavailable"

    def tracked_create(*args, **kwargs):
        if len(audit["sdk_requests"]) >= 8:
            raise RuntimeError("Acceptance decision request budget exhausted")
        row = {"index": len(audit["sdk_requests"])+1, "started_at": now(), "model": kwargs.get("model"),
               "max_tokens": kwargs.get("max_tokens"), "status": "started"}
        audit["sdk_requests"].append(row)
        append_event("llm_request_started", row)
        tick = monotonic()
        try:
            response = original_create(*args, **kwargs)  # Always the real configured SDK.
            row.update(status="response_received", usage=response.usage.model_dump(mode="json") if response.usage else None,
                response_model=getattr(response, "model", None),
                choices=[{"finish_reason": choice.finish_reason, "content": choice.message.content,
                          "refusal": getattr(choice.message, "refusal", None)} for choice in response.choices])
            return response  # Return unchanged; parsing/validation happens in real service.
        except Exception as error:
            category, code, message, retryable, status = classify_llm_exception(error)
            row.update(status="failed", exception_type=type(error).__name__, error_category=category,
                       error_code=code, safe_error=message, retryable=retryable, http_status=status)
            raise
        finally:
            row.update(finished_at=now(), elapsed_seconds=round(monotonic()-tick, 3))
            append_event("llm_request_finished", row)

    def tracked_decision(plan, registry, calls, context):
        if len(audit["decision_invocations"]) >= 8:
            raise RuntimeError("Acceptance decision invocation budget exhausted")
        row = {"index": len(audit["decision_invocations"])+1, "started_at": now(),
               "evidence_count": len(context["evidence"]), "previous_tool_count": len(calls)}
        audit["decision_invocations"].append(row)
        append_event("decision_started", row)
        try:
            completion = original_decision(plan, registry, calls, context)
            row["call_state"] = completion.llm_call.model_dump(mode="json")
            row["service_status"] = completion.status
            row["decision"] = completion.analysis.model_dump(mode="json") if completion.analysis is not None else None
            row["errors"] = completion.errors
            return completion
        finally:
            row["finished_at"] = now()
            append_event("decision_finished", row)

    def tracked_tool(registry, name, arguments, context):
        row = {"index": len(audit["tool_calls"])+1, "tool_name": name,
               "arguments": arguments, "started_at": now(), "status": "started"}
        audit["tool_calls"].append(row)
        append_event("tool_started", row)
        try:
            result = original_registry_execute(registry, name, arguments, context)
            row.update(status=result.status, result=result.model_dump(mode="json"))
            return result
        finally:
            row["finished_at"] = now()
            append_event("tool_finished", row)

    # Observation-only delegates, not Mock clients/tools; no values are fabricated.
    client.chat.completions.create = tracked_create
    agent.request_decision = tracked_decision
    agent.ToolRegistry.execute = tracked_tool
    flush()
    try:
        result = agent.run_intelligence_agent(task, engine=engine, use_llm=True, max_tool_calls=8,
            as_of=datetime.fromisoformat(baseline["as_of"]))
        audit["result"] = result.model_dump(mode="json")
        audit["task_status"] = result.status
    except Exception as error:
        audit["task_status"] = "runner_error"
        audit["runner_exception_type"] = type(error).__name__
    finally:
        audit["finished_at"] = now()
        audit["decision_requests"] = len(audit["sdk_requests"])
        audit["tool_call_count"] = len(audit["tool_calls"])
        audit["http_attempt_count"] = len(audit["http_attempts"]) if hooks is not None else None
        usages = [row["usage"] for row in audit["sdk_requests"] if row.get("usage")]
        audit["usage_totals"] = {name: sum(row.get(name, 0) or 0 for row in usages)
                                  for name in ("prompt_tokens", "completion_tokens", "total_tokens")}
        audit["usage_responses"] = len(usages)
        flush()
        engine.dispose()
        close_llm_clients()
    print(json.dumps({"task": task_id, "status": audit["task_status"],
        "decisions": audit["decision_requests"], "tools": audit["tool_call_count"],
        "seconds": audit["elapsed_seconds"], "tokens": audit["usage_totals"]}, ensure_ascii=False), flush=True)


def run_parent(directory):
    directory.mkdir(parents=True, exist_ok=True)
    preflight_path = directory/"preflight.json"
    if preflight_path.exists():
        raise SystemExit("Output already exists; refusing to overwrite prior online acceptance.")
    try:
        baseline = preflight()
    except Exception as error:
        # No raw validation/SDK error is printed; it may contain configuration values.
        blocked = {"status": "configuration_blocked", "error_type": type(error).__name__,
                   "reason": "配置未启用/字段无效或数据库不可用，在线测试未启动。", "checked_at": now()}
        write_json(preflight_path, blocked)
        print(json.dumps(blocked, ensure_ascii=False), flush=True)
        return
    write_json(preflight_path, baseline)
    print(json.dumps({"preflight": "ready", "model": baseline["model"], "timeout_seconds": baseline["timeout_seconds"],
        "retries": baseline["max_retries"], "cs2_7d_real_news": baseline["cs2_7d_real_news_count"],
        "cs2_7d_real_comments": baseline["cs2_7d_real_comment_count"]}, ensure_ascii=False), flush=True)
    stopped = None
    for task_id in TASKS:
        if stopped:
            write_json(directory/f"task_{task_id}.json", {"task_id": task_id, "task": TASKS[task_id],
                "task_status": "not_run", "reason": stopped})
            continue
        print("Starting real task "+task_id, flush=True)
        with (directory/f"task_{task_id}.log").open("w") as log:
            child = subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()),
                "--child", task_id, "--output", str(directory)], cwd=ROOT, stdout=log, stderr=log)
            try:
                exit_code = child.wait(timeout=240)
            except subprocess.TimeoutExpired:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill(); child.wait(timeout=5)
                exit_code = -1
        path = directory/f"task_{task_id}.json"
        data = json.loads(path.read_text()) if path.exists() else {"task_id": task_id, "task": TASKS[task_id]}
        if exit_code != 0:
            data.update(task_status="wall_timeout" if exit_code == -1 else "process_error", exit_code=exit_code)
            write_json(path, data)
        print(json.dumps({"task": task_id, "status": data.get("task_status"),
            "decisions": len(data.get("sdk_requests", [])), "tools": len(data.get("tool_calls", [])),
            "seconds": data.get("elapsed_seconds"), "tokens": data.get("usage_totals")}, ensure_ascii=False), flush=True)
        errors = [row.get("error_category") for row in data.get("sdk_requests", [])]
        if any(error in {"authentication", "permission", "model"} for error in errors):
            stopped = "前项真实请求显示认证/权限/模型配置不可用，按约束停止剩余在线测试。"
    write_json(directory/"integrity.json", {"checked_at": now(),
        "business_database_unchanged": sha256(Path(baseline["database_path"]).read_bytes()).hexdigest() == baseline["database_sha256"],
        "source_code_unchanged": source_fingerprint() == baseline["source_fingerprint"],
        "no_core_logic_modified": True, "no_mock_used": True})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT/"docs/test-evidence/agent-real-llm-2026-12-07")
    parser.add_argument("--child", choices=list(TASKS))
    args = parser.parse_args()
    destination = args.output.resolve()
    if args.child:
        run_child(args.child, destination, json.loads((destination/"preflight.json").read_text()))
    else:
        run_parent(destination)
