"""Explicitly triggered player-insight analysis with original-comment references."""

import logging

import plotly.graph_objects as go
import streamlit as st

from services.dashboard_service import safe_text
from services.hotspot_service import WINDOWS
from services.player_insight_service import analyze_stored_player_insights
from services.workbench_service import WorkbenchError, data_revision, evaluation_time, load_window_items
from ui_pages.common import chart_style, filters, original_item, query_key, saved_result, save_result, time_text

logger = logging.getLogger(__name__)
SECTIONS = {"main_topics": "关注主题", "player_needs": "玩家需求", "pain_points": "主要痛点",
            "version_feedback": "版本反馈", "activity_feedback": "活动评价",
            "feature_requests": "功能建议", "frequent_questions": "高频问题", "potential_needs": "潜在需求"}


def render(frame, settings, engine):
    options = filters(frame, settings, "wb_insight", all_games=False)
    if st.button("刷新玩家洞察", key="wb_insight_refresh"):
        st.session_state.pop("wb_result_insight", None)
        st.rerun()
    try:
        comments, truncated = load_window_items(engine, game=options["game"], window=options["window"],
                                                scope=options["scope"], source_type="community")
    except WorkbenchError as error:
        st.error(str(error))
        return
    st.caption(f"SQLite 当前范围社区评论 {len(comments)} 条 · 每次最多分析 20 条 · 原始新闻不作为社区评论")
    if truncated:
        st.warning("评论查询达到条数上限，可见记录不代表完整社区样本。")
    if not comments:
        st.info("数据不足：当前筛选没有真实社区评论，不使用 Steam/RSS 新闻或模拟讨论替代。"
                if options["scope"] == "real" else "当前筛选没有模拟社区评论。")
        return
    st.caption("点击运行后才会把当前范围评论发送给配置的 LLM；失败不生成替代结论。")
    signature = query_key("insight", options, data_revision(engine, frame))
    if st.button("运行玩家洞察分析", key="wb_insight_run", type="primary"):
        st.session_state.pop("wb_result_insight", None)
        try:
            as_of = evaluation_time()
            with st.spinner("正在分析评论并核对逐字证据…"):
                report = analyze_stored_player_insights({"game_name": options["game"],
                    "data_scope": options["scope"], "published_from": as_of-WINDOWS[options["window"]],
                    "published_to": as_of, "collected_to": as_of, "max_comments": 20},
                    engine=engine, allow_mock=options["scope"] == "mock")
            save_result("insight", signature, report)
        except Exception as error:
            logger.error("Insight page analysis failed type=%s", type(error).__name__)
            st.error("玩家洞察暂时不可用，请检查配置与数据库后重试。")
    report = saved_result("insight", signature)
    if report is None:
        st.info("尚无当前筛选的分析结果。页面打开不会调用 LLM。")
        selected = st.selectbox("查看待分析评论原文", list(range(len(comments))),
            format_func=lambda index: safe_text(comments[index].title, settings), key="wb_insight_preview")
        with st.expander("社区原始内容"):
            original_item(comments[selected], settings, key="wb_insight_preview_source")
        return
    if report.status not in {"success", "mock_analysis"} or report.result is None or report.result.analysis is None:
        message = safe_text("；".join(report.errors or ["当前筛选没有可用洞察结果。"]), settings)
        if report.status == "error":
            st.error(message)
        elif report.status == "unavailable":
            st.warning(message)
        else:
            st.info(message)
        return
    result, insight = report.result, report.result.analysis
    if result.is_mock:
        st.warning("模拟分析｜以下结论只来自明确标记的模拟讨论。")
    st.success("洞察已通过结构和输入引文校验；语义仍需运营人员复核。")
    st.caption(safe_text(f"{report.game_name} · 实际提交 {len(result.input_comments)} 条评论 · "
        f"生成时间 {time_text(result.analyzed_at)}（上海） · 模型自评 {insight.confidence:.2f}（非校准概率）", settings))
    for warning in result.warnings:
        st.caption(safe_text(warning, settings))
    figure = go.Figure(go.Pie(labels=["正面", "中性", "负面"],
        values=[insight.sentiment.positive, insight.sentiment.neutral, insight.sentiment.negative], hole=0.68,
        marker={"colors": ["#72D7A2", "#92A8C8", "#F28A9A"]}, textinfo="label+value",
        hovertemplate="%{label} · %{value} 条评论<extra></extra>"))
    figure.update_layout(title="逐条证据情绪标签（评论条数，不是玩家人数）")
    st.plotly_chart(chart_style(figure, 310), width="stretch", theme=None, key="wb_insight_sentiment")
    comments_by_id = {row.comment_id: row for row in result.input_comments}
    focus_key = f"wb_insight_focus_{signature}"
    for field, heading in SECTIONS.items():
        findings = getattr(insight, field)
        with st.expander(f"{heading} · {len(findings)} 项", expanded=field in {"main_topics", "player_needs"}):
            if not findings:
                st.caption("输入样本没有支持这一类别的分析，不填充推测性内容。")
            for index, finding in enumerate(findings):
                st.text(safe_text(finding.text, settings))
                st.caption(f"引用 {finding.support_count} 条评论 · 不能据此推断独立玩家人数")
                if st.button("查看此项引用原文", key=f"wb_insight_ref_{field}_{index}"):
                    st.session_state[focus_key] = finding.comment_ids
    focused = st.session_state.get(focus_key, list(comments_by_id))
    available = [key for key in focused if key in comments_by_id] or list(comments_by_id)
    st.subheader("对应原始评论与引文")
    selected_id = st.selectbox("选择引用评论", available,
        format_func=lambda key: safe_text(f"{comments_by_id[key].original.title} · {key[-8:]}", settings),
        key=f"wb_insight_original_{signature}")
    selected = comments_by_id[selected_id]
    with st.container(border=True):
        st.text(safe_text(selected.original.title, settings))
        original_item(selected.original, settings, key="wb_insight_original_source")
        for entry in insight.evidence:
            if entry.comment_id == selected_id:
                st.caption(f"情绪标签：{entry.sentiment}")
                st.text(safe_text(f"模型逐字引用：{entry.quote}", settings))
        st.caption(safe_text(f"来源 ID：{selected.original.external_id} · 评论 ID：{selected_id}", settings))
        if selected.truncated:
            st.caption("模型只收到截断片段；上方显示保存的原始评论预览。")
    st.caption(safe_text(result.notice, settings))
