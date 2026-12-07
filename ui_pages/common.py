"""Shared controls and safe evidence presentation for new workbench pages."""

from hashlib import sha256
import json

import pandas as pd
import streamlit as st

from analyzers.hotspot_analyzer import TOPICS
from collectors.steam_collector import STEAM_GAMES
from services.dashboard_service import DISPLAY_TIMEZONE, safe_text, safe_url

WINDOW_LABELS = {"最近24小时": "24h", "最近7天": "7d", "最近30天": "30d"}


def filters(frame, settings, prefix, *, all_games=True, topic=False):
    columns = st.columns(4 if topic else 3)
    games = list(STEAM_GAMES.values())
    games += sorted(set(frame["game_name"]) - set(games) - {"未关联游戏"})
    selected = columns[0].selectbox("游戏", ["全部游戏", *games] if all_games else games,
        key=f"{prefix}_game", format_func=lambda value: safe_text(value, settings))
    window = columns[1].selectbox("时间窗口", list(WINDOW_LABELS), index=1, key=f"{prefix}_window")
    scope = columns[2].selectbox("数据性质", ["真实数据", "模拟数据"], key=f"{prefix}_scope")
    category = columns[3].selectbox("热点类别", ["全部类别", *TOPICS], key=f"{prefix}_topic") if topic else "全部类别"
    if scope == "模拟数据":
        st.warning("模拟数据 / 模拟分析｜仅供演示，不能用于真实玩家热度、情绪或增长结论。", icon="⚠️")
    return {"game": None if selected == "全部游戏" else selected, "window": WINDOW_LABELS[window],
            "scope": "mock" if scope == "模拟数据" else "real", "topic": None if category == "全部类别" else category}


def chart_style(figure, height=350):
    figure.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        height=height, font={"color": "#B8C9DD", "family": "PingFang SC, Microsoft YaHei, sans-serif"},
        margin={"l": 15, "r": 15, "t": 30, "b": 25}, legend={"orientation": "h", "y": -0.2})
    return figure


def time_text(value):
    return pd.Timestamp(value).tz_convert(DISPLAY_TIMEZONE).strftime("%Y-%m-%d %H:%M")


def score_text(value):
    return "证据不足" if value is None else f"{value:.1f}"


def original_item(item, settings, *, key):
    st.caption(safe_text(f"{item.source_name} · {item.game_name or '未知游戏'} · {time_text(item.published_at)}（上海）", settings))
    if item.is_mock:
        st.warning("模拟原文：内容与互动字段为合成值。")
    st.text(safe_text(item.content[:10000] or "来源没有提供正文。", settings))
    if len(item.content) > 10000:
        st.caption("正文预览已截取；可打开原始链接查看完整内容。")
    url = safe_url(str(item.source_url) if item.source_url else None, settings)
    if url:
        st.link_button("打开原始来源", url, key=key)


def query_key(page, options, revision, **extra):
    return sha256(json.dumps([page, options, revision, extra], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def saved_result(page, signature):
    stored = st.session_state.get(f"wb_result_{page}")
    return stored["report"] if stored and stored["signature"] == signature else None


def save_result(page, signature, report):
    st.session_state[f"wb_result_{page}"] = {"signature": signature, "report": report}


def reset_analysis_results():
    for key in list(st.session_state):
        if key.startswith("wb_result_") or key == "agent_runs":
            del st.session_state[key]


def source_links(urls, settings, *, prefix):
    shown = 0
    for index, value in enumerate(urls):
        url = safe_url(str(value), settings)
        if url:
            shown += 1
            st.link_button(f"来源证据 {shown} ↗", url, key=f"{prefix}_{index}")
    if not shown:
        st.caption("没有可展示的公开来源链接；请通过关联记录 ID 和原文复核。")
