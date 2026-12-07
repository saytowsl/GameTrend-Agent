"""Hotspot ranking page."""

import pandas as pd
import streamlit as st

from services.workbench_service import WorkbenchError, load_hotspot_report
from services.dashboard_service import safe_text
from ui_pages.common import filters, original_item, score_text, source_links, time_text


def render(frame, settings, engine):
    options = filters(frame, settings, "wb_rank", topic=True)
    if st.button("刷新热点", key="wb_rank_refresh"):
        st.rerun()
    try:
        report = load_hotspot_report(engine, game=options["game"], window=options["window"], scope=options["scope"])
    except WorkbenchError as error:
        st.error(str(error))
        return
    st.caption(f"窗口内 {report.input_count} 条资料 · {len(report.hotspots)} 个候选 · 评估时间 {time_text(report.as_of)}（上海）")
    if report.truncated:
        st.warning("输入资料超过查询上限，榜单只覆盖返回的记录。")
    scoring = st.radio("评分视角", ["信息价值", "玩家热度"], horizontal=True, key="wb_rank_scoring")
    if not any(row.reviewed_score and row.reviewed_score.player_heat_score is not None for row in report.hotspots):
        st.info("暂无真实热度数据：新闻数量、赛事报道数量和模拟互动数不作为玩家热度。")
    st.caption("缺失维度显示证据不足；综合分需要全部正权重指标，信息价值仅使用 R/C/G。")
    st.caption("资讯相关性衡量原文是否属于目标游戏议题，用于核心榜准入；相关性 G 是既有社区议题代理分，两者均不等于真实玩家关注度。")
    excluded = [row for row in report.hotspots if not row.core_eligible]
    if excluded:
        st.warning(f"{len(excluded)} 条低相关性候选已从核心榜排除，原文仍保留。")
        with st.expander("低相关性资讯与排除依据"):
            for row in excluded:
                st.text(safe_text(row.hotspot_title, settings))
                for assessment in row.news_relevance:
                    st.text(safe_text("；".join(assessment.reasons), settings))
                source_links(row.evidence_urls, settings, prefix=f"excluded_{row.hotspot_id}")
    rows = [row for row in report.hotspots if row.core_eligible and
            (options["topic"] is None or row.topic_category == options["topic"])]
    if scoring == "玩家热度":
        rows = [row for row in rows if row.reviewed_score and row.reviewed_score.player_heat_score is not None]
        if not rows:
            st.info("暂无真实热度数据，不生成玩家热度排行榜。请先积累有来源的连续真实互动观测。")
            return
        rows.sort(key=lambda row: -row.reviewed_score.player_heat_score)
    if not rows:
        st.info("当前游戏、时间和类别条件下没有热点候选。可刷新或放宽筛选。")
        return
    st.dataframe(pd.DataFrame([{
        "热点名称": safe_text(row.hotspot_title, settings), "游戏": safe_text(row.game_name or "未关联游戏", settings), "分类": row.topic_category,
        "关联资讯数": len(row.related_news), "来源数": row.source_count,
        "首次发现（上海）": time_text(row.first_seen_at), "最近更新（上海）": time_text(row.last_seen_at),
        "综合评分": score_text(row.reviewed_score.composite_score),
        "信息价值": score_text(row.reviewed_score.information_value_score),
        "玩家热度": score_text(row.reviewed_score.player_heat_score),
        "可靠性": score_text(row.reviewed_score.reliability_score),
        "趋势": score_text(row.reviewed_score.trend_score), "一致性": score_text(row.reviewed_score.consistency_score),
        "相关性": score_text(row.reviewed_score.relevance_score),
        "资讯相关性": score_text(row.contextual_relevance_score),
        "相关性置信度": score_text(None if row.relevance_confidence is None else row.relevance_confidence*100),
        "人工复核": "待人工确认" if row.relevance_review_required else "规则上下文支持",
        "信息证据覆盖": f"{row.reviewed_score.information_evidence_coverage:.0%}",
        "聚合置信度": f"{row.aggregation_confidence:.2f}" if row.aggregation_confidence is not None else "单条，未聚合",
        "数据性质": "模拟" if row.is_mock_involved else "真实",
    } for row in rows]), hide_index=True, width="stretch")
    st.caption("完整信息价值不可计算的条目仅按已知相关性辅助浏览，不冒充完整评分排名；"
               "聚合置信度是规则启发值，不是校准概率。单来源的一致性未知，不是零分矛盾。")
    by_id = {row.hotspot_id: row for row in rows}
    selected_id = st.selectbox("查看热点证据", list(by_id), format_func=lambda key:
        safe_text(f"{by_id[key].game_name or '未知游戏'} · {by_id[key].topic_category} · {by_id[key].hotspot_title}", settings), key="wb_rank_selected")
    selected = by_id[selected_id]
    with st.container(border=True):
        st.subheader(safe_text(selected.hotspot_title, settings))
        st.caption(safe_text(f"{selected.game_name or '未关联游戏'} · {selected.topic_category} · "
                   f"信息证据置信度：{selected.confidence} · 关联范围：{selected.aggregation_scope}", settings))
        st.text(safe_text(selected.reviewed_score.heat_notice, settings))
        with st.expander("评分计算依据"):
            st.text(safe_text(selected.reviewed_score.score_notice, settings))
            st.caption(f"评分版本 {selected.reviewed_score.version} · 缺失项：{', '.join(selected.reviewed_score.missing_metrics) or '无'}")
            for title, value in selected.reviewed_score.evidence.items():
                st.text(safe_text(f"{title}：{value}", settings))
        with st.expander("事件聚合依据"):
            st.caption(f"聚合范围：{selected.aggregation_scope} · "
                       f"置信度：{selected.aggregation_confidence if selected.aggregation_confidence is not None else '单条不赋分'}")
            for pair in selected.aggregation_evidence:
                st.text(safe_text(f"{pair['left_external_id']} ↔ {pair['right_external_id']}\n" + "\n".join(pair['evidence']), settings))
            st.caption("每对成员都必须有直接规则证据，不以传递相似合并；每日赛况可按明确同届同阶段归组，细节仍在各篇原文。")
        with st.expander("资讯相关性依据"):
            for item, assessment in zip(selected.related_news, selected.news_relevance):
                st.text(safe_text(f"{item.title} · {assessment.category} · {assessment.status}\n" +
                    "；".join(assessment.reasons) + "\n" + "\n".join(assessment.evidence_spans), settings))
        for index, item in enumerate(selected.related_news):
            with st.expander(safe_text(f"{item.source_name} · {item.title}", settings)):
                original_item(item, settings, key=f"wb_rank_source_{index}")
        source_links(selected.evidence_urls, settings, prefix="wb_rank_evidence")
