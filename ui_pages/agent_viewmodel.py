"""Read-only presentation adapter. Never executes tools, changes results or invents fields."""

from datetime import datetime

STATUS = {
    "pending": ("待执行", "pending"), "running": ("执行中", "running"),
    "success": ("已完成", "success"), "partial": ("部分完成", "partial_success"),
    "partial_success": ("部分完成", "partial_success"),
    "insufficient_data": ("数据不足", "insufficient_data"),
    "needs_input": ("待补充任务", "pending"), "error": ("执行失败", "failed"),
    "failed": ("执行失败", "failed"), "limit_reached": ("调用预算已用尽", "failed"),
    "cancelled": ("已取消", "cancelled"),
}
MODES = {"rule": "Rule", "mock": "Mock", "real_llm": "Real LLM"}
TOOLS = {"search_game_news": "查询游戏资讯", "get_hotspots": "识别热点事件",
         "analyze_trends": "分析资讯发布趋势", "get_player_insights": "查询真实玩家反馈",
         "verify_evidence": "核验原始证据"}


def stamp(value):
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    except (ValueError, TypeError):
        return None


def seconds(start, finish):
    a, b = stamp(start), stamp(finish)
    try:
        return max(0, (b-a).total_seconds()) if a and b else None
    except (TypeError, AttributeError):
        return None


def duration_text(value):
    if value is None:
        return "未提供"
    return f"{value*1000:.0f} ms" if value < 1 else f"{value:.2f} s"


def state(value):
    label, code = STATUS.get(value, ("状态未提供", "pending"))
    return {"label": label, "code": code}


def call_summary(call):
    data = call.result.data
    if call.result.status == "error":
        return "；".join(error.message for error in call.result.errors) or "工具返回错误，未提供详细原因。"
    name = call.tool_name
    if name == "verify_evidence":
        if data.get("valid") is False:
            return "核验未通过："+"；".join(data.get("issues", []))
        if data.get("valid") is True:
            return f"已核验 {data.get('checked_claims', '未提供')} 条结论；统计项 {data.get('checked_statistics', '未提供')}。"
    if name == "search_game_news":
        return f"返回 {len(data.get('items', []))} 条资讯；查询匹配数 {data.get('matched_count', '未提供')}。"
    if name == "get_hotspots":
        return f"返回 {len(data.get('hotspots', []))} 个热点；输入资讯 {data.get('input_count', '未提供')} 条。"
    if name == "analyze_trends":
        return f"已采集资讯发布数量 {data.get('publication_count', '未提供')} 条；不是玩家讨论热度。"
    if name == "get_player_insights":
        return f"真实评论样本 {data.get('sample_count', '未提供')} 条；不是独立玩家人数。"
    return "工具未提供可展示的摘要结构。"


def verified(result):
    checks = [call for call in result.calls if call.tool_name == "verify_evidence"]
    last = checks[-1] if checks else None
    valid = bool(last and last.result.status == "success" and last.result.data.get("valid") is True)
    return last, valid


def renderable_claim(claim, evidence):
    for ref in claim.citations:
        item = evidence.get(ref.evidence_id)
        if item is None or item.is_mock or str(item.evidence_url) != str(ref.evidence_url):
            return False
    if claim.kind == "source_fact":
        return any(claim.text in evidence[ref.evidence_id].title+"\n"+evidence[ref.evidence_id].excerpt for ref in claim.citations)
    return bool(claim.citations)


def empty_reasons(result):
    """Only explicit errors/statuses; no fabricated diagnosis of unavailable data."""
    reasons = []
    if not result.plan:
        reasons.extend(result.errors or ["任务尚未形成有效查询计划。"])
    for call in result.calls:
        label = TOOLS.get(call.tool_name, call.tool_name)
        if call.result.status == "error":
            reasons.extend(f"{label}：{error.message}" for error in call.result.errors)
        elif call.result.status == "insufficient_data":
            reasons.append(f"{label}返回数据不足，未获得满足本次条件的可用证据。")
        if call.tool_name == "verify_evidence" and call.result.data.get("valid") is False:
            reasons.append("证据核验未通过："+"；".join(call.result.data.get("issues", [])))
    if not reasons:
        reasons.extend(result.errors or ["本次工具没有返回可引用证据；后端未提供更具体原因。"])
    return list(dict.fromkeys(reasons))


def build_view(result):
    evidence = {item.evidence_id: item for item in result.evidence}
    last_check, is_verified = verified(result)
    report = result.report
    claims = [claim for claim in report.claims if renderable_claim(claim, evidence)] if report and is_verified and result.execution_metadata.get("tool_mode")!="mock_tool" else []
    decisions = result.llm_calls
    requests = sum(row["attempted"] is True for row in decisions) if all(type(row.get("attempted")) is bool for row in decisions) else None
    stages = []
    def add(name, status, detail, elapsed=None):
        stages.append({"name":name, **state(status), "detail":detail, "duration":duration_text(elapsed)})
    add("任务规划", "success" if result.plan else "needs_input" if result.status == "needs_input" else "failed",
        " / ".join(result.plan.goals) if result.plan else "；".join(result.errors))
    llm_duration = sum(row["duration_ms"] for row in decisions)/1000 if decisions and all(isinstance(row.get("duration_ms"), (int,float)) for row in decisions) else None
    decision_state = "failed" if any(row.get("status") in {"failed","blocked"} for row in decisions) else "success" if decisions else "pending"
    add("LLM 决策", decision_state, "Rule 路径 · 未启用 LLM" if result.run_mode == "rule" else
        f"{len(decisions)} 条决策记录 · "+("；".join(row.get("error_code") or "" for row in decisions if row.get("error_code")) or "由调用审计记录状态"), llm_duration)
    if result.run_mode == "rule":
        stages[-1]["label"] = "未启用"
    queries = [call for call in result.calls if call.tool_name != "verify_evidence"]
    statuses = {call.result.status for call in queries}
    tool_state = "pending" if not queries else "partial_success" if "success" in statuses and len(statuses)>1 else "failed" if "error" in statuses else "insufficient_data" if "insufficient_data" in statuses else "success"
    tool_durations = [seconds(call.started_at,call.finished_at) for call in queries]
    add("工具调用", tool_state, "；".join(call_summary(call) for call in queries) or "尚未执行查询工具。",
        sum(tool_durations) if tool_durations and None not in tool_durations else None)
    add("证据核验", "success" if is_verified else "failed" if last_check else "pending",
        call_summary(last_check) if last_check else "尚未执行最终证据核验。",
        seconds(last_check.started_at,last_check.finished_at) if last_check else None)
    add("报告生成", result.status if report and is_verified else "failed" if result.status in {"error","limit_reached"} else "insufficient_data" if result.status=="insufficient_data" else "pending",
        f"发布 {len(claims)} 条已关联证据的内容。" if report and is_verified else "没有通过核验的最终报告。")
    return {"state":state(result.status), "mode":MODES.get(result.run_mode,"未提供"), "stages":stages,
        "requests":requests, "tools":len(result.calls), "evidence":len(result.evidence),
        "duration":"未提供", "claims":claims, "is_verified":is_verified,
        "reasons":empty_reasons(result), "last_check":last_check,
        "suppressed_claims":len(report.claims)-len(claims) if report else 0}
