"""Five real SQLite tools; no collection, network calls, fabricated feedback or writes."""

from collections import Counter
from hashlib import sha256
import json
import re
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from agents.intelligence_models import (
    Evidence, HotspotsResult, InsightsResult, SearchResult, ToolQuery, ToolResult,
    TrendsResult, VerificationResult, VerifyArguments, WINDOWS,
)
from analyzers.hotspot_analyzer import classify_topic
from analyzers.relevance_analyzer import assess_news_relevance
from database.models import ContentRecord
from services.data_fusion_service import query_fused_data
from services.hotspot_service import analyze_hotspots
from tools.registry import ToolContext, ToolRegistry, ToolSpec
from utils.normalizer import ContentItem, normalize_content_item


def evidence_for(item) -> Evidence:
    url = str(item.source_url)
    identity = f"{item.game_name}|{item.source_type}|{item.source_name}|{item.external_id}|{url}"
    return Evidence(evidence_id="ev_"+sha256(identity.encode()).hexdigest()[:20], evidence_url=url,
        game_name=item.game_name, source_name=item.source_name, source_type=item.source_type,
        title=item.title, excerpt=item.content[:900], published_at=item.published_at,
        collected_at=item.collected_at, is_mock=item.is_mock,
        record_ref=f"{item.source_name}:{item.external_id}")


def _matches(item, options):
    if options.keyword and options.keyword.casefold() not in (item.title+" "+item.content).casefold():
        return False
    if options.topic_category and options.topic_category not in {
            classify_topic(item).topic_category, assess_news_relevance(item).category}:
        return False
    return True


def _read(options: ToolQuery, context: ToolContext, source_type="news"):
    result = query_fused_data({"game_name": options.game_name, "data_scope": "real",
        "source_type": source_type, "published_from": context.plan.as_of-WINDOWS[options.window],
        "published_to": context.plan.as_of, "limit": 500}, engine=context.engine)
    if result.status != "success":
        raise RuntimeError("SQLite query unavailable")
    return [item for item in result.items if item.collected_at <= context.plan.as_of and _matches(item, options)], result.truncated


def query_provenance(name, options, context, rows, truncated, metrics):
    snapshot = [{"record_ref": f"{row.source_name}:{row.external_id}",
        "source_url": str(row.source_url), "source_name": row.source_name,
        "source_type": row.source_type, "is_mock": row.is_mock,
        "record_sha256": sha256(row.model_dump_json().encode()).hexdigest()} for row in rows]
    document = {"tool_name": name, "arguments": options.model_dump(mode="json"),
        "game_name": context.plan.game_name, "published_from": (context.plan.as_of-WINDOWS[options.window]).isoformat(),
        "published_to": context.plan.as_of.isoformat(), "data_scope": "real", "query_limit": 500,
        "truncated": truncated, "records": snapshot, "metrics": metrics}
    identifier = "query_"+sha256(json.dumps(document, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]
    document["query_id"] = identifier
    context.queries[identifier] = document
    return document


def search_game_news(options: ToolQuery, context: ToolContext) -> ToolResult:
    rows, truncated = _read(options, context)
    selected = [row for row in rows if assess_news_relevance(row).status != "low"][:options.limit]
    evidence = [evidence_for(row) for row in selected]
    return ToolResult(tool_name="search_game_news", status="success" if selected else "insufficient_data",
        data=SearchResult(items=[{"title": row.title, "evidence_id": ev.evidence_id,
            "category": classify_topic(row).topic_category,
            "relevance": assess_news_relevance(row).model_dump()} for row, ev in zip(selected, evidence)],
            matched_count=len(rows), truncated=truncated or len(rows)>options.limit).model_dump(), evidence=evidence,
        notices=["真实 SQLite 资讯样本；明确低相关记录仅从本结果排除，未删除原文。",
                 "未返回全部记录或查询截断时，不能据此判断完整网络覆盖。"])


def get_hotspots(options: ToolQuery, context: ToolContext) -> ToolResult:
    report = analyze_hotspots({"game_name": options.game_name, "data_scope": "real",
        "window": options.window, "as_of": context.plan.as_of, "limit": 500}, engine=context.engine)
    if report.status != "success":
        raise RuntimeError("hotspot query failed")
    rows = [row for row in report.hotspots if row.core_eligible and
            (not options.topic_category or options.topic_category == row.topic_category)]
    rows = [row for row in rows if not options.keyword or options.keyword.casefold() in row.hotspot_title.casefold()][:options.limit]
    evidence = {ev.evidence_id: ev for row in rows for item in row.related_news if (ev := evidence_for(item))}
    data = HotspotsResult(hotspots=[{"hotspot_id": row.hotspot_id, "title": row.hotspot_title,
        "category": row.topic_category, "news_count": len(row.related_news), "source_count": row.source_count,
        "review_required": row.relevance_review_required,
        "reviewed_score": row.reviewed_score.model_dump(mode="json"),
        "evidence_ids": [evidence_for(item).evidence_id for item in row.related_news]} for row in rows],
        input_count=report.input_count, excluded_count=sum(not row.core_eligible for row in report.hotspots))
    return ToolResult(tool_name="get_hotspots", status="success" if rows else "insufficient_data",
        data=data.model_dump(), evidence=list(evidence.values()), notices=[*report.notices,
        "关联资讯数不是玩家讨论数；证据不足的评分保持未知。"])


def analyze_trends(options: ToolQuery, context: ToolContext) -> ToolResult:
    rows, truncated = _read(options, context)
    counts = Counter()
    for row in rows:
        stamp = row.published_at.astimezone(ZoneInfo("Asia/Shanghai"))
        bucket = stamp.replace(minute=0, second=0, microsecond=0) if options.window == "24h" else stamp.replace(hour=0, minute=0, second=0, microsecond=0)
        counts[bucket.isoformat()] += 1
    sampled = rows[:options.limit]
    return ToolResult(tool_name="analyze_trends", status="success" if rows else "insufficient_data",
        data=TrendsResult(series=[{"bucket": key, "publication_count": counts[key]} for key in sorted(counts)],
            publication_count=len(rows), evidence_sample_count=len(sampled), truncated=truncated).model_dump(),
        evidence=[evidence_for(row) for row in sampled],
        provenance=query_provenance("analyze_trends", options, context, rows, truncated, {"publication_count": len(rows)}), notices=[
            "仅为 SQLite 已采集资讯发布数量，不是玩家热度或讨论量；不能推断库外趋势。",
            "来源引文只返回有上限的样本，不能用样本证明全网统计。"])


def get_player_insights(options: ToolQuery, context: ToolContext) -> ToolResult:
    rows, truncated = _read(options, context, "community")
    all_rows = rows
    rows = rows[:options.limit]
    evidence = [evidence_for(row) for row in rows]
    return ToolResult(tool_name="get_player_insights", status="success" if rows else "insufficient_data",
        data=InsightsResult(comments=[{"evidence_id": ev.evidence_id, "comment_id": ev.record_ref, "quote": ev.excerpt,
            "stored_topic": row.topic_category, "stored_sentiment": row.sentiment} for row, ev in zip(rows, evidence)],
            sample_count=len(rows)).model_dump(), evidence=evidence,
        provenance=query_provenance("get_player_insights", options, context, all_rows, truncated, {"sample_count": len(rows)}), notices=[
            "返回真实原始评论及已有标签，未伪装成已持久化的 LLM 洞察；语义推断由 Agent 明确标记。",
            "评论样本不等于独立玩家人数或总体需求；没有真实评论时不会用新闻/模拟数据替代。",
            "查询结果可能被上限截断。" if truncated else "已按任务范围读取实际评论。"])


def verify_evidence(options: VerifyArguments, context: ToolContext) -> ToolResult:
    issues = []
    for index, statistic in enumerate(options.statistics):
        saved = context.queries.get(statistic.query_id)
        if saved is None or saved["metrics"].get(statistic.metric) != statistic.value:
            issues.append(f"statistic_{index}:unknown_or_wrong_query")
            continue
        query = ToolQuery.model_validate(saved["arguments"])
        rows, truncated = _read(query, context, "community" if saved["tool_name"] == "get_player_insights" else "news")
        fresh = query_provenance(saved["tool_name"], query, context, rows, truncated,
            {"sample_count": len(rows[:query.limit])} if saved["tool_name"] == "get_player_insights" else {"publication_count": len(rows)})
        if fresh != saved:
            issues.append(f"statistic_{index}:query_records_missing_or_changed")
    cited = {citation.evidence_id for claim in options.claims for citation in claim.citations}
    urls = [str(context.evidence[key].evidence_url) for key in cited if key in context.evidence]
    with Session(context.engine) as session:
        rows = session.scalars(select(ContentRecord).where(ContentRecord.source_url.in_(urls),
            ContentRecord.is_mock.is_(False), ContentRecord.game_name == context.plan.game_name)).all()
        current = {ev.evidence_id: ev for row in rows
                   if (ev := evidence_for(normalize_content_item(ContentItem.model_validate(row)))) is not None}
    for index, claim in enumerate(options.claims):
        used = []
        if len({(ref.evidence_id, str(ref.evidence_url)) for ref in claim.citations}) != len(claim.citations):
            issues.append(f"claim_{index}:duplicate_reference")
        for ref in claim.citations:
            item = context.evidence.get(ref.evidence_id)
            if item is None or str(item.evidence_url) != str(ref.evidence_url):
                issues.append(f"claim_{index}:unknown_or_wrong_reference")
                continue
            if current.get(ref.evidence_id) != item:
                issues.append(f"claim_{index}:database_evidence_missing_or_changed")
                continue
            used.append(item)
        if claim.kind == "source_fact" and not any(claim.text in item.title+"\n"+item.excerpt for item in used):
            issues.append(f"claim_{index}:fact_not_a_source_quote")
        if context.plan.intent == "player_insights" and claim.kind != "operational_hypothesis" and any(item.source_type != "community" for item in used):
            issues.append(f"claim_{index}:player_task_requires_comment_records")
        if claim.kind == "model_inference" and (context.plan.intent == "player_insights" or
                re.search(r"玩家|大家|排队|抱怨|需求|情绪|players|community sentiment", claim.text, re.I)):
            if not used or any(item.source_type != "community" or not item.record_ref for item in used):
                issues.append(f"claim_{index}:no_real_player_feedback")
        if claim.kind != "source_fact" and re.search(r"(?:评论|样本|sample_count).{0,15}(?:为0|为零|=0|为空)|(?:库内|采集|资讯|新闻|评论|样本).{0,20}\d+|\d+\s*(?:篇|条|名|位)", claim.text, re.I):
            issues.append(f"claim_{index}:statistic_requires_query_reference")
        if claim.kind != "source_fact" and re.search(r"\d+(?:\.\d+)?\s*[%％]|已实现增长|保证增长|真实玩家热度排名|真实玩家讨论量", claim.text, re.I):
            issues.append(f"claim_{index}:unsupported_effect_or_player_heat")
        for url in re.findall(r"https?://[^\s<>\"'）)\]，。；]+", claim.text, re.I):
            if url.rstrip(".,;!") not in {str(item.evidence_url) for item in used}:
                issues.append(f"claim_{index}:unlisted_inline_url")
    data = VerificationResult(valid=not issues, checked_claims=len(options.claims), checked_statistics=len(options.statistics), issues=issues)
    return ToolResult(tool_name="verify_evidence", status="success", data=data.model_dump(),
                      notices=[data.meaning])


def build_registry() -> ToolRegistry:
    registry = ToolRegistry()
    for name, description, arguments, output, handler in (
        ("search_game_news", "查询 SQLite 中目标游戏、时间范围及主题的真实资讯，返回原文证据。", ToolQuery, SearchResult, search_game_news),
        ("get_hotspots", "查询实际聚合热点与评分，不把新闻数解释为玩家讨论量。", ToolQuery, HotspotsResult, get_hotspots),
        ("analyze_trends", "按发布时间统计实际已采集资讯数量，非玩家热度。", ToolQuery, TrendsResult, analyze_trends),
        ("get_player_insights", "读取真实评论和已有标签，缺少评论时明确返回数据不足。", ToolQuery, InsightsResult, get_player_insights),
        ("verify_evidence", "回查 SQLite、证据 ID/URL、原文事实引句和推断/假设边界。", VerifyArguments, VerificationResult, verify_evidence),
    ):
        registry.register(ToolSpec(name, description, arguments, output, handler))
    return registry
