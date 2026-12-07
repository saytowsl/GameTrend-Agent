"""Live SQLite dashboard and collection controls for GameTrend Agent."""

from html import escape
import json
import logging
from math import ceil
from uuid import uuid4

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from collectors.rss_collector import load_rss_sources
from collectors.steam_collector import STEAM_GAMES
from config import PROJECT_ROOT, get_settings
from database.db import get_engine, init_db
from services import ingestion_service
from services.dashboard_service import (
    CHANNEL_COLORS, DISPLAY_TIMEZONE, filter_records, latest_collection_time,
    load_collection_reports, load_dashboard_data, safe_text, safe_url, source_counts,
)
from ui_pages import agent, growth, hotspots, insights, trends
from ui_pages.common import reset_analysis_results

logger = logging.getLogger(__name__)
PROJECT_NAME = "GameTrend Agent——游戏热点监测与 AI 分析系统"
PAGES = {"首页概览": "overview", "热点资讯列表": "news", "Steam 游戏动态": "steam",
         "社区讨论": "community", "采集管理": "collect", "热点排行榜": "hotspots",
         "热点趋势分析": "trends", "玩家洞察": "insights", "增长创意中心": "growth", "Agent 对话工作区": "agent"}
SENTIMENTS = {"positive": "正向", "neutral": "中性", "negative": "负向"}
STATUS_LABELS = {"success": "成功", "partial_failure": "部分失败", "failed": "失败", "skipped": "已跳过"}

STYLE = """
<style>
:root { color-scheme: dark; }
.stApp { background: #0b1017; color: #e8eef5; }
[data-testid="stMainBlockContainer"] { max-width: 1540px; padding: 2.2rem 2.8rem 3rem; }
[data-testid="stHeader"] { background: rgba(11,16,23,.9); }
[data-testid="stSidebar"] { background: #101721; border-right: 1px solid #243041; }
[data-testid="stSidebar"] > div:first-child { padding-top: 1.8rem; }
html, body, .stApp { font-family: Inter, -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Microsoft YaHei', sans-serif; }
h1 { font-size: 1.9rem !important; font-weight: 750 !important; letter-spacing: -.045em; padding-top: .1rem !important; }
h2 { font-size: 1.4rem !important; font-weight: 650 !important; letter-spacing: -.025em; }
h3 { font-size: 1.08rem !important; font-weight: 650 !important; }
[data-testid="stCaptionContainer"] { color: #91a1b5; }
[data-testid="stMetric"] { padding: 18px 18px 16px; background: linear-gradient(135deg,#16212c,#111923); border: 1px solid #293547; border-radius: 14px; min-height: 112px; }
[data-testid="stMetricLabel"] { color: #a0afc1; font-size: .78rem; }
[data-testid="stMetricValue"] { color: #f0f6fc; font-size: 1.9rem; letter-spacing: -.045em; }
.st-key-metric_total [data-testid="stMetricValue"] { color: #b8f34a; }
.st-key-metric_mock [data-testid="stMetricValue"] { color: #f6b85d; }
.st-key-metric_time [data-testid="stMetricValue"] { font-size: 1.35rem; padding-top: 7px; }
[data-testid="stVerticalBlockBorderWrapper"] > div { border-color: #273347 !important; border-radius: 14px !important; }
[data-testid="stSidebar"] [data-testid="stRadio"] label { border-radius: 9px; padding: .45rem .3rem; }
[data-testid="stSidebar"] [data-testid="stRadio"] label:hover { background: #1a2735; }
[data-testid="stSidebar"] [data-testid="stRadio"] label:has(input:checked) { background: #233221; color: #c2ff68; }
[data-testid="stSidebar"] hr { border-color: #273347; }
.brand { display:flex; align-items:center; gap:11px; margin:0 0 28px; }
.brand-icon { background:#b8f34a; color:#10160b; border-radius:11px; width:42px; height:42px; display:grid; place-items:center; font-size:24px; font-weight:850; }
.brand-name { font-size:20px; font-weight:750; letter-spacing:-.04em; }
.brand-sub { color:#7e91aa; font-size:10px; letter-spacing:.16em; margin-top:3px; }
.eyebrow { font-size:10px; font-weight:650; letter-spacing:.2em; color:#a6ca79; margin:6px 0 12px; }
.connection { text-align:right; color:#a4bac1; font-size:11px; padding:7px 0; }
.connection span { color:#b8f34a; }
.source-title { font-size:14px; font-weight:650; margin-bottom:12px; }
.source-state { font-size:13px; color:#c0cede; }
.pill { display:inline-block; font-size:10px; padding:3px 8px; border-radius:6px; margin:0 6px 6px 0; background:#223043; color:#b8c9dd; }
.pill.mock { background:#45331b; color:#ffd38b; border:1px solid #796038; }
.pill.positive { background:#183a30; color:#82ddbd; }
.pill.negative { background:#452832; color:#f6a5b6; }
.pill.neutral { background:#26364b; color:#b2c9ed; }
.item-title { margin:3px 0 10px; font-size:16px; font-weight:650; line-height:1.6; color:#edf3fa; overflow-wrap:anywhere; }
.item-text { color:#c2cfde; font-size:13px; line-height:1.9; white-space:pre-wrap; overflow-wrap:anywhere; }
.item-meta { color:#879bb3; font-size:11px; margin-top:15px; line-height:1.8; }
.manage-note { color:#91a1b5; font-size:12px; line-height:1.85; min-height:46px; }
.stButton button[kind="primary"] { background:#B8F34A !important; border-color:#B8F34A !important; color:#10160b !important; }
.stButton button[kind="primary"] p { color:#10160b !important; font-weight:700; }
@media(max-width:850px) { [data-testid="stMainBlockContainer"] { padding:1.5rem 1rem 2rem; } h1 { font-size:1.5rem !important; } [data-testid="stMetricValue"] { font-size:1.55rem; } [data-testid="stSidebarCollapseButton"] { visibility:visible !important; opacity:1 !important; } }
</style>
"""


def local_time(value, *, compact=False) -> str:
    if value is None or pd.isna(value):
        return "暂无记录"
    timestamp = pd.Timestamp(value)
    timestamp = timestamp.tz_localize("UTC") if timestamp.tzinfo is None else timestamp
    return timestamp.tz_convert(DISPLAY_TIMEZONE).strftime("%m/%d %H:%M" if compact else "%Y-%m-%d %H:%M")


def _html_text(value, settings) -> str:
    return escape(safe_text(value, settings))


def _report_json(report, settings):
    def redact(value):
        if isinstance(value, dict):
            return {key: redact(item) for key, item in value.items()}
        if isinstance(value, list):
            return [redact(item) for item in value]
        return safe_text(value, settings) if isinstance(value, str) else value
    return json.dumps(redact(report.model_dump(mode="json")), ensure_ascii=False, indent=2)


def _record_table(frame, settings):
    table = pd.DataFrame({
        "标题": frame["title"].map(lambda value: safe_text(value, settings)),
        "游戏名称": frame["game_name"].map(lambda value: safe_text(value, settings)),
        "数据来源": frame["source_name"].map(lambda value: safe_text(value, settings)),
        "发布时间（上海）": frame["published_at"].map(local_time),
        "数据类型": frame["source_type"].map({"news": "新闻", "community": "社区讨论"}),
        "是否模拟": frame["is_mock"].map({True: "⚠ 是 · 模拟数据", False: "否 · 真实数据"}),
        "原始链接": frame["source_url"].map(lambda value: safe_url(value, settings)),
    })
    st.dataframe(table, hide_index=True, width="stretch", column_config={
        "标题": st.column_config.TextColumn(width="large"),
        "原始链接": st.column_config.LinkColumn("原文", display_text="打开原文"),
    })


def _source_states(frame, reports, rss_config):
    latest = {}
    for report in reports:
        for source in report.sources:
            latest.setdefault(source.source_id, source)
    states = []
    counts = source_counts(frame)
    for collector, label in (("steam", "Steam"), ("rss", "RSS"), ("mock", "模拟社区")):
        entries = [source for source in latest.values() if source.collector == collector]
        if collector == "rss":
            enabled = [source for source in rss_config.sources if source.enabled]
            if rss_config.errors:
                states.append((label, "配置异常", "#F292A1", "请检查 RSS 配置文件"))
                continue
            if not enabled:
                states.append((label, "未配置" if not rss_config.sources else "已停用", "#91A1B5", "配置来源后可独立采集"))
                continue
            active = {f"rss:{source.url}" for source in enabled}
            entries = [entry for entry in entries if entry.source_id in active]
        statuses = {entry.status for entry in entries}
        if statuses & {"failed", "partial_failure"}:
            label_status, color = ("部分失败", "#F6B85D") if statuses & {"success", "partial_failure"} else ("采集失败", "#F292A1")
        elif "success" in statuses:
            label_status, color = "最近采集成功", "#B8F34A"
        elif "skipped" in statuses:
            label_status, color = "上次已跳过", "#91A1B5"
        else:
            label_status, color = ("已有数据", "#76B7F5") if counts.get(label, 0) else ("待采集", "#91A1B5")
        states.append((label, label_status, color, "显示历史入库/任务状态，不主动探测远端连接"))
    return states


def _chart_style(figure, *, height=335):
    figure.update_layout(template="plotly_dark", height=height, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)", font={"family": "PingFang SC, Microsoft YaHei, sans-serif", "color": "#9BAEC4", "size": 11},
        margin={"l": 12, "r": 12, "t": 25, "b": 25},
        legend={"orientation": "h", "y": -0.14, "x": 0, "font": {"size": 10}})
    return figure


def render_overview(frame, reports, rss_config, settings):
    counts = source_counts(frame)
    latest, from_report = latest_collection_time(frame, reports)
    metrics = [("已采集数据总量", f"{len(frame):,}", "metric_total"),
               ("Steam 新闻", f"{counts['Steam']:,}", "metric_steam"),
               ("RSS 新闻", f"{counts['RSS']:,}", "metric_rss"),
               ("模拟社区数据", f"{counts['模拟社区']:,}", "metric_mock"),
               ("最近一次采集", local_time(latest, compact=True), "metric_time")]
    for column, (label, value, key) in zip(st.columns(5), metrics):
        with column, st.container(key=key):
            st.metric(label, value, help="优先采用当前数据库的任务结束时间；无报告时取真实新闻采集时间。模拟时间不作为采集时间。" if key == "metric_time" else None)
    st.caption("时间显示：上海时区（UTC+8） · " + ("最近采集时间来自任务报告" if from_report else "历史任务未记录时，采集时间依据真实新闻入库记录"))
    for column, (name, state, color, note) in zip(st.columns(3), _source_states(frame, reports, rss_config)):
        with column, st.container(border=True):
            st.markdown(f'<div class="source-title">{name}</div><div class="source-state"><span style="color:{color}">●</span> {state}</div>', unsafe_allow_html=True)
            st.caption(note)
    if frame.empty:
        st.info("数据库已连接，当前暂无数据。请前往「采集管理」启动首次采集。")
        return
    left, right = st.columns([1, 1.4])
    with left, st.container(border=True):
        st.subheader("来源分布")
        st.caption("SQLite 存储构成 · 包含明确标记的模拟数据")
        labels = [name for name, count in counts.items() if count]
        pie = go.Figure(go.Pie(labels=labels, values=[counts[name] for name in labels], hole=.76,
            sort=False, textinfo="none", marker={"colors": [CHANNEL_COLORS[name] for name in labels], "line": {"color": "#111923", "width": 3}},
            hovertemplate="%{label}<br>%{value} 条入库记录<extra></extra>"))
        pie.add_annotation(text=f'<b style="font-size:30px;color:#EDF3FA">{len(frame):,}</b><br>条入库记录', x=.5, y=.5, showarrow=False)
        st.plotly_chart(_chart_style(pie), width="stretch", theme=None, config={"displayModeBar": False}, key="source_distribution")
    with right, st.container(border=True):
        st.subheader("游戏数据数量")
        st.caption("按来源分列入库记录 · 不是玩家讨论量或真实热度排名")
        names = list(STEAM_GAMES.values())
        names += sorted(set(frame["game_name"]) - set(names))
        bar = go.Figure()
        for channel in labels:
            values = [int(((frame["game_name"] == game) & (frame["channel"] == channel)).sum()) for game in names]
            bar.add_bar(name=channel, x=[_html_text(name, settings) for name in names], y=values, marker_color=CHANNEL_COLORS[channel],
                        hovertemplate="%{x}<br>入库记录：%{y} 条<extra>%{fullData.name}</extra>")
        _chart_style(bar)
        bar.update_layout(barmode="stack", bargap=.5)
        bar.update_yaxes(rangemode="tozero", gridcolor="#263141", title="记录数（条）", zeroline=False)
        bar.update_xaxes(tickfont={"size": 10}, showgrid=False)
        st.plotly_chart(bar, width="stretch", theme=None, config={"displayModeBar": False}, key="game_record_counts")
    st.subheader("最新真实资讯")
    real = frame.loc[~frame["is_mock"]].head(6)
    if real.empty:
        st.info("当前仅有模拟数据，尚无真实新闻。")
    else:
        _record_table(real, settings)


def _reset_news_page():
    st.session_state["news_page"] = 1


def _clear_news_filters():
    defaults = {"news_games": [], "news_sources": [], "news_keyword": "",
                "news_scope": "仅真实数据", "news_page": 1}
    if "news_dates_default" in st.session_state:
        defaults["news_dates"] = st.session_state["news_dates_default"]
    for key, value in defaults.items():
        st.session_state[key] = value
    st.session_state.pop("news_detail", None)


def render_news(frame, settings):
    if frame.empty:
        st.info("暂无资讯。请先在「采集管理」采集真实新闻或生成模拟数据。")
        return
    with st.container(border=True):
        a, b, c = st.columns([1, 1, 1.2])
        games = a.multiselect("游戏筛选", sorted(frame["game_name"].unique()),
                              format_func=lambda value: safe_text(value, settings), key="news_games", on_change=_reset_news_page)
        sources = b.multiselect("来源筛选", sorted(frame["source_name"].unique()),
                                format_func=lambda value: safe_text(value, settings), key="news_sources", on_change=_reset_news_page)
        local_dates = frame["published_at"].dt.tz_convert(DISPLAY_TIMEZONE).dt.date
        st.session_state["news_dates_default"] = (local_dates.min(), local_dates.max())
        dates = c.date_input("发布时间范围", value=(local_dates.min(), local_dates.max()),
                             key="news_dates", format="YYYY/MM/DD", on_change=_reset_news_page)
        a, b = st.columns([3, 1])
        keyword = a.text_input("关键词搜索", placeholder="搜索标题、正文、游戏或来源 · 支持中文", key="news_keyword", on_change=_reset_news_page)
        scope = b.selectbox("数据范围", ["仅真实数据", "全部记录", "仅模拟数据"], key="news_scope", on_change=_reset_news_page)
        st.button("重置筛选", on_click=_clear_news_filters, key="reset_news")
    if len(dates) == 1:
        st.info("请选择结束日期以应用完整时间范围。")
    selected = filter_records(frame, games=games, sources=sources, start=dates[0] if len(dates) == 2 else None,
        end=dates[1] if len(dates) == 2 else None, keyword=keyword, scope=scope)
    st.caption(f"匹配 {len(selected):,} 条 / 共 {len(frame):,} 条 · 发布时间按上海时区显示")
    if selected.empty:
        st.info("没有匹配当前条件的资讯，请调整或重置筛选。")
        return
    a, b = st.columns([1, 4])
    size = a.selectbox("每页条数", [20, 50, 100], key="news_page_size", on_change=_reset_news_page)
    pages = max(1, ceil(len(selected) / size))
    if st.session_state.get("news_page", 1) > pages:
        st.session_state["news_page"] = 1
    page = b.number_input("页码", min_value=1, max_value=pages, value=1, step=1, key="news_page")
    shown = selected.iloc[(page - 1) * size:page * size]
    _record_table(shown, settings)
    with st.expander("正文预览与原始来源"):
        titles = shown.set_index("id")["title"].to_dict()
        record_id = st.selectbox("选择资讯", list(titles), format_func=lambda value: safe_text(titles[value], settings), key="news_detail")
        row = shown.loc[shown["id"] == record_id].iloc[0]
        if row["is_mock"]:
            st.warning("这是一条模拟数据，正文和互动信息不能作为真实结论。")
        st.text(safe_text(row["content"][:6000] or "该来源未提供正文或摘要。", settings))
        url = safe_url(row["source_url"], settings)
        if url:
            st.link_button("打开原始链接", url)


def render_steam(frame, settings):
    st.caption("Steam News 新闻流，包含开发者公告及聚合资讯；分类以来源链接为依据，正文为原文摘录。")
    official_only = st.toggle("仅显示可识别的开发者公告", value=False, key="steam_official_only")
    real_steam = frame.loc[(frame["channel"] == "Steam") & ~frame["is_mock"]]
    for tab, (app_id, name) in zip(st.tabs(list(STEAM_GAMES.values())), STEAM_GAMES.items()):
        with tab:
            selected = real_steam.loc[real_steam["app_id"] == app_id].copy()
            selected["official"] = selected["source_url"].fillna("").str.contains("/steam_community_announcements/|/announcements/detail/", regex=True)
            if official_only:
                selected = selected.loc[selected["official"]]
            st.caption(f"APPID {app_id} · 已入库 {len(selected)} 条符合条件的真实记录 · 展示最新 5 条")
            if selected.empty:
                st.info(f"{name} 暂无符合条件的公告或新闻，可前往「采集管理」运行 Steam 采集。")
            for _, row in selected.head(5).iterrows():
                with st.container(border=True):
                    kind = "开发者公告" if row["official"] else "Steam 聚合资讯"
                    st.markdown(f'<span class="pill">{kind}</span><span class="pill">真实新闻</span>'
                        f'<div class="item-title">{_html_text(row["title"], settings)}</div>'
                        f'<div class="item-text">{_html_text(row["content"][:260] or "来源未提供正文，请查看原文。", settings)}</div>'
                        f'<div class="item-meta">{local_time(row["published_at"])} · 上海时间</div>', unsafe_allow_html=True)
                    url = safe_url(row["source_url"], settings)
                    if url:
                        st.link_button("查看原文 ↗", url)


def render_community(frame, settings):
    st.warning("模拟社区演示区｜以下内容、发布时间、点赞数、评论数及情感标签均为合成数据，不是真实玩家反馈，不用于真实热点趋势结论。", icon="⚠️")
    community = frame.loc[frame["is_mock"] & (frame["source_type"] == "community")]
    if community.empty:
        st.info("暂无模拟讨论，可前往「采集管理」生成带明确标记的演示数据。")
        return
    a, b, c = st.columns(3)
    game = a.selectbox("社区游戏", ["全部游戏", *STEAM_GAMES.values()], key="community_game")
    topic = b.selectbox("话题类别", ["全部话题", *sorted(community["topic_category"].dropna().unique())],
                         format_func=lambda value: safe_text(value, settings), key="community_topic")
    sentiment = c.selectbox("情感标签", ["全部情感", *SENTIMENTS], format_func=lambda value: SENTIMENTS.get(value, value), key="community_sentiment")
    if game != "全部游戏":
        community = community.loc[community["game_name"] == game]
    if topic != "全部话题":
        community = community.loc[community["topic_category"] == topic]
    if sentiment != "全部情感":
        community = community.loc[community["sentiment"] == sentiment]
    st.caption(f"当前匹配 {len(community)} 条模拟讨论 · 按模拟发布时间排序 · 每次最多展示 24 条")
    if community.empty:
        st.info("当前筛选条件下没有模拟讨论。")
    for offset in range(0, min(len(community), 24), 2):
        for column, (_, row) in zip(st.columns(2), community.iloc[offset:offset + 2].iterrows()):
            with column, st.container(border=True):
                emotion = row["sentiment"] if row["sentiment"] in SENTIMENTS else "neutral"
                st.markdown('<span class="pill mock">模拟数据</span>'
                    f'<span class="pill">{_html_text(row["topic_category"], settings)}</span>'
                    f'<span class="pill {emotion}">{SENTIMENTS[emotion]}</span>'
                    f'<div class="item-title">{_html_text(row["game_name"], settings)}</div>'
                    f'<div class="item-text">{_html_text(row["content"], settings)}</div>'
                    f'<div class="item-meta">模拟点赞 {int(row["like_count"])} · 模拟评论 {int(row["comment_count"])}<br>'
                    f'模拟发布时间 {local_time(row["published_at"])}</div>', unsafe_allow_html=True)


def _schedule_collection(kind):
    if not st.session_state.get("collection_busy"):
        st.session_state["pending_collection"] = kind
        st.session_state["collection_busy"] = True


def _show_collection_report(report, settings):
    text = f"新增 {report.totals.inserted_count} 条 · 重复跳过 {report.totals.duplicate_count} 条 · 失败记录 {report.totals.failed_count} 条 · 来源失败 {report.totals.source_failure_count} 个"
    if report.status == "failed":
        st.error("本次采集失败。" + text)
    elif report.status == "partial_failure":
        st.warning("本次采集部分完成。" + text)
    elif report.status == "skipped":
        st.info("本次任务已跳过，没有启用或符合条件的来源。")
    else:
        st.success("采集完成。" + text)
    st.caption(f"开始 {local_time(report.started_at)} · 结束 {local_time(report.finished_at)} · 耗时 {report.duration_seconds:.1f} 秒（上海时区）")
    st.dataframe(pd.DataFrame([{
        "来源": safe_text(source.source_name, settings), "数据性质": "模拟" if source.is_mock else "真实",
        "状态": STATUS_LABELS.get(source.status, source.status), "采集": source.collected_count,
        "新增": source.inserted_count, "重复": source.duplicate_count,
        "失败记录": source.failed_count, "来源失败": source.source_failure_count,
    } for source in report.sources]), hide_index=True, width="stretch")
    with st.expander("错误、警告及报告下载"):
        messages = [*report.errors]
        for source in report.sources:
            messages.extend(f"{source.source_name}：{message}" for message in [*source.errors, *source.warnings])
        for message in messages:
            st.text(safe_text(message, settings))
        if not messages:
            st.caption("本次任务没有错误或警告。")
        st.download_button("下载本次采集报告 JSON", _report_json(report, settings),
                           file_name="gametrend_collection_report.json", mime="application/json")


def render_collection(engine, reports, rss_config, settings):
    st.caption("所有按钮调用统一采集服务并写入当前 SQLite。采集完成后自动刷新数据；接口不可用时保留真实错误状态。")
    with st.expander("采集参数", expanded=False):
        a, b = st.columns(2)
        app_ids = a.multiselect("Steam 游戏", list(STEAM_GAMES), default=list(STEAM_GAMES),
                                format_func=lambda value: STEAM_GAMES[value], key="collect_games")
        steam_count = b.number_input("每款 Steam 新闻条数", min_value=1, max_value=100, value=10, key="collect_steam_count")
        a, b, c = st.columns(3)
        rss_limit = a.number_input("每个 RSS 来源上限", min_value=1, max_value=100, value=settings.rss_max_items_per_source, key="collect_rss_limit")
        mock_count = b.number_input("模拟讨论条数", min_value=50, max_value=100, value=80, key="collect_mock_count")
        seed = c.number_input("固定随机种子", min_value=0, max_value=2147483647, value=42, key="collect_mock_seed")
    actions = [("all", "采集全部数据", "依次运行 Steam、已启用 RSS 与模拟社区；分别统计真实与模拟结果。"),
               ("steam", "采集 Steam 数据", "获取所选游戏的新闻流，保留原始来源链接。"),
               ("rss", "采集 RSS 数据", f"当前启用 {sum(source.enabled for source in rss_config.sources)} 个来源；空配置会明确报告为跳过。"),
               ("mock", "生成模拟社区数据", "生成带醒目标记的社区演示数据；相同种子与时间基准会去重。")]
    busy = bool(st.session_state.get("collection_busy"))
    for offset in (0, 2):
        for column, (kind, label, note) in zip(st.columns(2), actions[offset:offset + 2]):
            with column, st.container(border=True):
                st.subheader(label)
                st.markdown(f'<div class="manage-note">{note}</div>', unsafe_allow_html=True)
                st.button(label, key=f"collect_{kind}", type="primary" if kind == "all" else "secondary",
                    width="stretch", disabled=busy or (kind == "steam" and not app_ids),
                    on_click=_schedule_collection, args=(kind,))
    pending = st.session_state.pop("pending_collection", None)
    if pending:
        try:
            path = PROJECT_ROOT / "data" / "reports" / f"ingestion_ui_{uuid4().hex}.json"
            with st.status("正在采集并写入 SQLite…", expanded=True) as progress:
                st.write("采集请求设置了超时与失败处理，请等待任务完成。")
                common = {"engine": engine, "report_path": path}
                if pending == "all":
                    report = ingestion_service.run_all_collectors(steam_app_ids=app_ids, steam_count=steam_count,
                        rss_max_items=rss_limit, mock_count=mock_count, mock_seed=seed, **common)
                elif pending == "steam":
                    report = ingestion_service.run_steam_collector(app_ids, count=steam_count, **common)
                elif pending == "rss":
                    report = ingestion_service.run_rss_collector(settings.rss_sources_path, max_items=rss_limit, **common)
                else:
                    report = ingestion_service.run_mock_collector(mock_count, seed=seed, **common)
                if not isinstance(report, ingestion_service.CollectionReport):
                    raise TypeError("Collector returned an invalid report")
                st.session_state["last_collection_report"] = report.model_dump(mode="json")
                st.session_state.pop("collection_ui_error", None)
                progress.update(label="采集任务已结束", state="error" if report.status in {"failed", "partial_failure"} else "complete")
        except Exception as error:
            logger.error("Dashboard collection failed: %s", type(error).__name__)
            st.session_state["collection_ui_error"] = "采集任务未能完成，请检查终端日志后重试。页面没有输出服务凭据或原始异常。"
        finally:
            st.session_state["collection_busy"] = False
        st.rerun()
    if st.session_state.get("collection_ui_error"):
        st.error(st.session_state["collection_ui_error"])
    previous = st.session_state.get("last_collection_report")
    latest = ingestion_service.CollectionReport.model_validate(previous) if previous else (reports[0] if reports else None)
    st.subheader("最近采集任务")
    if latest:
        _show_collection_report(latest, settings)
    else:
        st.info("当前数据库尚无采集任务报告。点击任一采集按钮即可创建。")


def main() -> None:
    st.set_page_config(page_title=PROJECT_NAME, page_icon="🎮", layout="wide", initial_sidebar_state="auto")
    st.markdown(STYLE, unsafe_allow_html=True)
    try:
        settings = get_settings()
        logging.basicConfig(level=settings.log_level)
        engine = get_engine()
        init_db(engine)
        frame = load_dashboard_data(engine)
        reports = load_collection_reports(str(engine.url.database), session_report=st.session_state.get("last_collection_report"))
        rss_config = load_rss_sources(settings.rss_sources_path)
    except Exception as error:
        logger.error("Dashboard initialization failed: %s", type(error).__name__)
        st.title("GameTrend Agent")
        st.error("数据库或环境配置暂时不可用。请检查 SQLite 路径、文件权限和配置格式后刷新。")
        st.stop()
    with st.sidebar:
        st.markdown('<div class="brand"><div class="brand-icon">G›</div><div><div class="brand-name">GameTrend</div><div class="brand-sub">AGENT / INTELLIGENCE</div></div></div>', unsafe_allow_html=True)
        st.caption("工作台导航")
        requested = st.query_params.get("page", "overview")
        initial = next((name for name, slug in PAGES.items() if slug == requested), "首页概览")
        page = st.radio("工作台导航", list(PAGES), index=list(PAGES).index(initial),
                        key="navigation", label_visibility="collapsed")
        if st.query_params.get("page") != PAGES[page]:
            st.query_params["page"] = PAGES[page]
        st.divider()
        st.caption("LOCAL WORKSPACE")
        st.markdown("**SQLite 数据工作区**")
        st.caption(f"{len(frame):,} 条记录 · {int(frame['is_mock'].sum()):,} 条明确标记为模拟")
        if st.button("刷新数据", key="refresh_dashboard", width="stretch"):
            reset_analysis_results()
            st.rerun()
        st.caption("真实资讯与模拟演示分开展示。\n\n全部时间使用上海时区 UTC+8。")
    a, b = st.columns([4, 1])
    a.markdown('<div class="eyebrow">GAMING INTELLIGENCE / LOCAL WORKSPACE</div>', unsafe_allow_html=True)
    b.markdown('<div class="connection"><span>●</span> SQLITE · 已连接</div>', unsafe_allow_html=True)
    if page != "Agent 对话工作区":
        st.title(PROJECT_NAME)
        st.caption("游戏热点监测与增长洞察工作台 · 真实资讯、模拟演示与效果假设明确区分。")
    st.header(page)
    if page == "首页概览":
        render_overview(frame, reports, rss_config, settings)
    elif page == "热点资讯列表":
        render_news(frame, settings)
    elif page == "Steam 游戏动态":
        render_steam(frame, settings)
    elif page == "社区讨论":
        render_community(frame, settings)
    elif page == "采集管理":
        render_collection(engine, reports, rss_config, settings)
    else:
        renderer = {"热点排行榜": hotspots.render, "热点趋势分析": trends.render,
                    "玩家洞察": insights.render, "增长创意中心": growth.render,
                    "Agent 对话工作区": agent.render}[page]
        try:
            renderer(frame, settings, engine)
        except Exception as error:
            logger.error("Workbench page failed: %s", type(error).__name__)
            st.error("当前工作台页面暂时不可用，请刷新或调整筛选；原始异常和凭据不会显示。")


if __name__ == "__main__":
    main()
