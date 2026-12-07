"""SQLite publication distribution, explicitly distinct from player heat."""

import pandas as pd
import plotly.express as px
import streamlit as st

from services.workbench_service import WorkbenchError, load_trend_view
from services.dashboard_service import safe_text
from ui_pages.common import chart_style, filters, original_item


def render(frame, settings, engine):
    options = filters(frame, settings, "wb_trend", topic=True)
    if st.button("刷新趋势", key="wb_trend_refresh"):
        st.rerun()
    try:
        view = load_trend_view(engine, game=options["game"], window=options["window"],
                               scope=options["scope"], topic=options["topic"])
    except WorkbenchError as error:
        st.error(str(error))
        return
    label = "模拟" if view.is_mock else "真实来源资讯"
    st.warning(f"没有真实互动时间序列，热度证据不足。当前图表展示 {label} 的 SQLite 资讯发布时间数量，不是玩家讨论量或玩家热度。"
               "趋势曲线为零只说明所选库内没有该类别的记录。", icon="⚠️")
    if view.truncated:
        st.warning("筛选结果超过查询上限，图表只显示返回的数据。")
    if not view.points:
        st.info("当前条件没有资讯记录，暂无可绘制的发布分布。")
        return
    points = pd.DataFrame([row.model_dump(mode="python") for row in view.points])
    points["bucket"] = pd.to_datetime(points["bucket"], utc=True).dt.tz_convert("Asia/Shanghai")
    points = points.rename(columns={"bucket": "发布时间（上海）", "count": "资讯条数", "topic_category": "热点类别"})
    figure = px.line(points, x="发布时间（上海）", y="资讯条数", color="热点类别", markers=True,
                     hover_data={"资讯条数": True})
    figure.update_traces(line={"width": 2})
    figure.update_layout(title="资讯发布数量（模拟讨论单独标记）" if view.is_mock else "资讯发布数量")
    st.subheader("资讯发布数量")
    st.plotly_chart(chart_style(figure, 420), width="stretch", theme=None, key="wb_trend_plot")
    st.caption(f"所选窗口内 {len(view.records)} 条资讯 · 主题类别 {points['热点类别'].nunique()} 个 · 上海时区")
    if view.records:
        titles = {index: f"{row.game_name or '未知游戏'} · {row.title}" for index, row in enumerate(view.records)}
        index = st.selectbox("查看趋势对应原文", list(titles),
            format_func=lambda value: safe_text(titles[value], settings), key="wb_trend_original")
        with st.container(border=True):
            original_item(view.records[index], settings, key="wb_trend_source_link")
