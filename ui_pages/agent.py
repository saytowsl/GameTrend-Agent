"""Evidence-first workspace. Business execution remains in the existing Agent."""

from html import escape
import json
import re

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from agents.intelligence_agent import run_intelligence_agent
from services.dashboard_service import safe_text, safe_url
from services.workbench_service import evaluation_time
from ui_pages.agent_style import STYLE
from ui_pages.agent_viewmodel import TOOLS, build_view, call_summary, duration_text, seconds, state
from ui_pages.common import chart_style, time_text

EXAMPLES = [
    ("热点追踪", "分析 CS2 最近 7 天热点。"),
    ("跨游戏比较", "比较 CS2 和 Dota 2 的近期动态。"),
    ("版本更新", "查询 CS2 最近 30 天的版本更新，并列出原始来源。"),
    ("玩家反馈与痛点", "分析 CS2 最近 7 天的真实玩家反馈和痛点，没有真实评论请明确说明。"),
    ("内容运营创意", "根据 CS2 最近 30 天热点生成三个内容运营创意，标明证据和待验证假设。"),
]
GOALS = ["游戏热点", "版本更新", "资讯发布趋势", "玩家反馈和痛点", "内容运营创意", "综合情报"]


def text(value, settings):
    value = safe_text(value, settings)
    value = re.sub(r"\bBearer\s+[A-Za-z0-9_.\-/+=]+", "Bearer [已隐藏]", value, flags=re.I)
    value = re.sub(r"(?i)(https?://)[^/\s@]+@", r"\1[已隐藏]@", value)
    value = re.sub(r"(?i)(\b(?:LLM_|OPENAI_|STEAM_)?API[_-]?KEY\s*[=:]\s*)[^\s,;\"']+",r"\1[已隐藏]",value)
    return re.sub(r"\bsk-[A-Za-z0-9_-]{12,}", "[已隐藏]", value)


def html(value, settings):
    return escape(text(value, settings))


def payload(value, settings):
    if isinstance(value, dict):
        return {key: "[已隐藏]" if re.search(r"api.?key|secret|password|authorization|headers|cookie|access.?token", key, re.I)
                else payload(item, settings) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [payload(item, settings) for item in value]
    return text(value, settings) if isinstance(value, str) else value


def badge(label, code="pending"):
    return f'<span class="agent-badge {code}">{escape(label)}</span>'


def _fill(query):
    st.session_state["agent_prompt"] = query


def _compose():
    game = st.session_state.get("agent_compose_game", "CS2")
    window = st.session_state.get("agent_compose_window", "最近7天")
    goal = st.session_state.get("agent_compose_goal", "游戏热点")
    tail = "，给出三个有证据的内容运营建议，并标明待验证假设" if goal == "内容运营创意" else "，列出原始证据；数据不足请明确说明"
    _fill(f"分析 {game} {window}的{goal}{tail}。")


def _section(title, subtitle):
    st.markdown(f'<div class="agent-section">{escape(title)} <small>{escape(subtitle)}</small></div>', unsafe_allow_html=True)


def _source_link(ref, settings, key, label="打开原始来源 ↗"):
    url = safe_url(str(ref.evidence_url), settings)
    if url:
        st.link_button(label, url, key=key)
    else:
        st.caption("该链接无法安全展示；请通过证据 ID 核查。")


def _claims(claims, settings, prefix):
    for index, claim in enumerate(claims):
        st.text(text(claim.text, settings))
        for j, ref in enumerate(claim.citations):
            _source_link(ref, settings, f"{prefix}_{index}_{j}", f"{ref.evidence_id} ↗")


def _stages(result, view, settings):
    _section("执行状态", "EXECUTION STATUS")
    blocks = []
    for index, stage in enumerate(view["stages"], 1):
        blocks.append(f'<div class="agent-stage"><div class="num">STEP {index:02d}</div>'
            f'<div class="name">{stage["name"]}</div>{badge(stage["label"], stage["code"])}'
            f'<div class="detail" title="{html(stage["detail"],settings)}">{html(stage["detail"],settings)}</div>'
            f'<div class="time">耗时 · {stage["duration"]}</div></div>')
    st.markdown('<div class="agent-stage-grid">'+"".join(blocks)+'</div>', unsafe_allow_html=True)
    with st.expander("Agent 任务规划"):
        if result.plan:
            plan = result.plan
            st.text(text(f"{plan.game_name} · {plan.window} · {' / '.join(plan.goals)}", settings))
            st.caption(" → ".join(plan.planned_tools))
            for assumption in plan.assumptions:
                st.caption(text(assumption, settings))
        for stage in view["stages"]:
            st.text(text(f"{stage['name']} · {stage['label']} · {stage['detail']}", settings))
        st.caption("阶段耗时未提供时保留空缺；没有模拟逐步进度。")


def _trace(result, settings, prefix):
    with st.expander(f"执行轨迹 · {len(result.calls)} 次工具尝试", expanded=False):
        if not result.calls and not result.llm_calls:
            st.info("本次没有执行工具或模型调用；请先补充有效任务。")
        rows = []
        for index, row in enumerate(result.llm_calls, 1):
            label = "成功" if row.get("status") == "success" else "失败" if row.get("status") == "failed" else "未发起请求"
            rows.append({"时间":row.get("started_at"), "类型":"LLM 决策", "label":f"LLM 决策 {index} · {label}",
                "duration":duration_text(row["duration_ms"]/1000 if row.get("duration_ms") is not None else None), "llm":row})
        for call in result.calls:
            rows.append({"时间":call.started_at.isoformat(), "类型":"工具调用", "label":f"{call.index}. {call.tool_name} · {call.result.status}",
                "duration":duration_text(seconds(call.started_at,call.finished_at)), "call":call})
        for index, row in enumerate(sorted(rows, key=lambda row: row["时间"] or ""), 1):
            call = row.get("call")
            detail = call_summary(call) if call else row["llm"].get("error_code") or "响应状态来自模型调用审计。"
            execution = call.execution_mode if call else row["llm"].get("execution_mode", "未提供")
            title = TOOLS.get(call.tool_name, call.tool_name) if call else "LLM 决策"
            st.markdown(f'<div class="agent-step"><div class="agent-step-index">{index:02d}</div><div class="agent-step-body">'
                f'<div class="agent-step-title">{html(title, settings)}</div>'
                f'<div class="agent-step-sub">{html(execution, settings)} · {html(row["duration"],settings)} · '
                f'{html(time_text(row["时间"]) if row["时间"] else "时间未提供",settings)}（上海）</div></div></div>', unsafe_allow_html=True)
            st.text(text(detail, settings))
            if call:
                for error in call.result.errors:
                    label = {"duplicate_call":"重复查询已拦截", "tool_timeout":"工具超时", "invalid_arguments":"参数错误", "scope_mismatch":"查询范围不匹配"}.get(error.code, "工具执行异常")
                    st.warning(text(f"{label} · {error.code} · {error.message}", settings))
                if call.result.evidence:
                    st.caption("关联证据 · "+" · ".join(item.evidence_id for item in call.result.evidence))
            with st.expander(text(row["label"],settings)):
                raw = {"arguments":call.arguments, "reason":call.reason, "result":call.result.model_dump(mode="json")} if call else row["llm"]
                st.code(json.dumps(payload(raw,settings),ensure_ascii=False,indent=2),language="json")


def _evidence(result, view, settings, prefix):
    with st.expander(f"证据中心 · {view['evidence']} 条原始记录", expanded=not bool(result.evidence)):
        if not result.evidence:
            st.markdown('<div class="agent-empty"><strong>本次任务未获得可引用证据，当前不发布未经支持的事实结论。</strong>'
                '<p>以下原因来自实际任务与工具状态。</p></div>',unsafe_allow_html=True)
            for reason in view["reasons"]:
                st.caption(text(reason,settings))
            return
        st.caption("检索到不等于已核验。核验只证明引用溯源，不代表独立事实核查或推断语义已经证实。")
        for index, item in enumerate(result.evidence):
            linked = [claim for claim in view["claims"] if any(ref.evidence_id == item.evidence_id for ref in claim.citations)]
            with st.container(border=True):
                st.markdown(f'<div class="agent-evidence-title">{html(item.title, settings)}</div>',unsafe_allow_html=True)
                col, right = st.columns([3,1])
                col.caption(text(f"{item.source_name} · {time_text(item.published_at)}（上海） · {item.source_type}",settings))
                is_mock = item.is_mock or result.execution_metadata.get("tool_mode") == "mock_tool"
                submitted = {ref.get("evidence_id") for claim in (view["last_check"].arguments.get("claims",[]) if view["last_check"] else []) for ref in claim.get("citations",[])}
                failed = item.evidence_id in submitted and not view["is_verified"]
                label = "Mock 工具证据 / 测试输入" if is_mock else "核验未通过" if failed else "引用核验通过" if linked and view["is_verified"] else "已检索 · 未被报告引用"
                right.markdown(badge(label,"insufficient_data" if is_mock else "failed" if failed else "success" if linked else "pending"),unsafe_allow_html=True)
                st.text(text(item.excerpt or "来源未提供正文摘要。",settings))
                st.caption(text(f"证据 ID · {item.evidence_id}"+(f" · 原始记录 · {item.record_ref}" if item.record_ref else ""),settings))
                st.caption("数据标记 · 模拟" if is_mock else "数据标记 · is_mock=False；不代表已独立核实")
                with st.expander("对应结论" if linked else "本条证据的使用状态"):
                    if linked:
                        for claim in linked: st.text(text(claim.text,settings))
                    else:
                        st.caption("没有已发布结论引用本条证据；未将检索结果自动转为事实。")
                _source_link(item,settings,f"{prefix}_ev_{index}")


def _report(result, view, settings, prefix):
    _section("分析报告", "INTELLIGENCE REPORT")
    claims = view["claims"]
    with st.container(border=True):
        st.markdown('<div class="agent-report-section"><span>A</span>核心摘要</div>',unsafe_allow_html=True)
        if result.report:
            st.markdown(f'<div class="agent-report-title">{html(result.report.title, settings)}</div>',unsafe_allow_html=True)
        plan = result.plan
        st.text(text(f"游戏：{plan.game_name if plan else '未提供'}  /  时间范围：{plan.window if plan else '未提供'}  /  任务状态：{view['state']['label']}",settings))
        st.caption(f"数据覆盖 · 本次返回 {len(result.evidence)} 条证据，涉及 {len({item.source_name for item in result.evidence})} 个来源；不代表全网覆盖。")
        if plan:
            from agents.intelligence_models import WINDOWS
            st.caption(f"查询范围 · {time_text(plan.as_of-WINDOWS[plan.window])} — {time_text(plan.as_of)}（上海）")
        facts = [claim for claim in claims if claim.kind == "source_fact"]
        if facts:
            st.caption("主要发现 · 以下为通过引用核验的原文说法")
            for fact in facts[:2]:
                preview=" ".join(fact.text.split())
                st.text(text(preview[:160]+("…（原文预览，完整引文见下方）" if len(preview)>160 else ""),settings))
        else:
            st.info(text("暂无可发布的原文事实；"+(view["reasons"][0] if not result.evidence else "当前没有通过核验并逐字对应原始来源的事实结论。"),settings))
        if view["suppressed_claims"]:
            st.warning("部分报告内容不满足当前证据展示条件，已隐藏；请查看执行轨迹中的核验结果。")
    with st.container(border=True):
        st.markdown('<div class="agent-report-section"><span>B</span>原始事实</div>',unsafe_allow_html=True)
        if facts:
            _claims(facts[:2],settings,prefix+"_facts")
            if len(facts)>2:
                with st.expander(f"查看其余 {len(facts)-2} 条原文事实"):
                    _claims(facts[2:],settings,prefix+"_more_facts")
        else:
            st.caption("没有通过证据核验的原文事实；不以模型推断或新闻统计补填。")
    with st.container(border=True):
        st.markdown('<div class="agent-report-section"><span>C</span>热点与趋势</div>',unsafe_allow_html=True)
        hotspot_calls = [call for call in result.calls if call.tool_name=="get_hotspots" and call.result.status=="success"]
        trend_calls = [call for call in result.calls if call.tool_name=="analyze_trends" and call.result.status=="success"]
        if hotspot_calls:
            rows=hotspot_calls[-1].result.data.get("hotspots",[])
            table=pd.DataFrame([{key:text(row.get(source,"未提供"),settings) for key,source in
                (("热点事件","title"),("分类","category"),("关联资讯数","news_count"),("关联来源数","source_count"))} for row in rows])
            st.caption("工具返回的热点候选 · 关联资讯数量不是独立玩家讨论量")
            st.dataframe(table,hide_index=True,width="stretch")
            for row in rows:
                st.caption(text("候选证据 · "+" · ".join(row.get("evidence_ids",[])),settings))
        else:
            status = next((call.result.status for call in reversed(result.calls) if call.tool_name=="get_hotspots"),None)
            st.caption("热点数据不足：热点工具未返回可用候选。" if status=="insufficient_data" else "本任务未获得成功的热点查询结果；不补造热点事件。")
        if trend_calls:
            call=trend_calls[-1]; rows=call.result.data.get("series",[])
            st.caption(text(f"资讯发布数量 · {call.result.data.get('publication_count','未提供')} 条 · 查询 {call.result.provenance.get('query_id','未提供')}",settings))
            if rows:
                figure=go.Figure(go.Bar(x=[row["bucket"] for row in rows],y=[row["publication_count"] for row in rows],marker_color="#B8F34A"))
                chart_style(figure,height=245);figure.update_layout(title="资讯发布数量",showlegend=False)
                figure.update_yaxes(title="条数",rangemode="tozero",dtick=1)
                st.plotly_chart(figure,width="stretch",theme=None,key=prefix+"_trend",config={"displayModeBar":False})
        else:
            st.caption("资讯时间序列未提供：本次没有成功的 analyze_trends 结果，不根据单篇新闻绘制趋势。")
        st.info("暂无真实玩家热度数据。本区仅展示工具返回的资讯发布与事件关联信息。")
    with st.container(border=True):
        st.markdown('<div class="agent-report-section"><span>D</span>模型推断</div>',unsafe_allow_html=True)
        inferences=[claim for claim in claims if claim.kind=="model_inference"]
        if inferences:
            _claims(inferences,settings,prefix+"_inferences")
        else:
            st.caption("本次没有可发布的模型推断。"+("Rule 路径不生成模型推断。" if result.run_mode=="rule" else "后端未返回通过核验的推断内容。"))
        st.caption("推断置信度 · 未提供；引用通过不等于语义已被证明。")
    with st.container(border=True):
        st.markdown('<div class="agent-report-section"><span>E</span>运营假设</div>',unsafe_allow_html=True)
        ideas=[claim for claim in claims if claim.kind=="operational_hypothesis"]
        for index,idea in enumerate(ideas,1):
            with st.expander(f"运营假设 {index:02d} · 待验证",expanded=True):
                st.text(text(idea.text,settings))
                st.caption("以上为后端返回的假设与方案原文；不表示已产生增长效果。")
                for j,ref in enumerate(idea.citations):_source_link(ref,settings,f"{prefix}_idea_{index}_{j}",ref.evidence_id+" ↗")
                with st.expander("执行要素完整性"):
                    st.text("创意名称：未提供独立字段\n目标人群：未提供独立字段\n用户问题：未提供独立字段\n执行步骤：未提供结构化字段\n验证指标：未提供独立字段\n风险清单：未提供独立字段")
        if not ideas:
            st.caption("本次未返回通过核验的运营假设；不补造创意、玩家需求或预期增长效果。")
    if result.report:
        with st.expander("报告局限与数据不足",expanded=False):
            for notice in result.report.limitations: st.text(text(notice,settings))


def show_result(result, settings, prefix="agent_result"):
    view=build_view(result)
    st.markdown(f'<div class="agent-result-heading"><strong>任务执行结果</strong><div class="meta">'
        f'{badge(view["mode"])}{badge(view["state"]["label"],view["state"]["code"])}</div></div>',unsafe_allow_html=True)
    mode_description={"rule":"规则规划与报告","mock":"Mock 协议测试","real_llm":"真实 LLM 规划与报告"}.get(result.run_mode,"模式未提供")
    st.caption(f"{mode_description} · 工具尝试 {len(result.calls)}/{result.max_tool_calls} · 最终状态来自后端执行结果")
    if result.execution_metadata.get("tool_mode")=="mock_tool":
        st.warning("Mock 工具模式：当前结果为测试输入，不能作为真实游戏事实。")
    for error in result.errors: st.warning(text(error,settings))
    for col,(label,value) in zip(st.columns(5),[("LLM 决策请求数",view["requests"] if view["requests"] is not None else "未提供"),
        ("工具调用次数",view["tools"]),("证据数量",view["evidence"]),("总执行耗时",view["duration"]),("运行模式",view["mode"]) ]):
        col.metric(label,str(value))
    _stages(result,view,settings)
    _trace(result,settings,prefix)
    _evidence(result,view,settings,prefix)
    _report(result,view,settings,prefix)


def render(frame, settings, engine):
    st.markdown(STYLE,unsafe_allow_html=True)
    with st.container(key="agent_workspace"):
        runs=st.session_state.get("agent_runs",[])
        if not runs:
            st.markdown('<div class="agent-hero"><div class="agent-kicker">GAMETREND / AGENT WORKSPACE</div>'
                '<h2>从游戏动态，到有据可查的行动。</h2><p>提出情报任务，查看执行路径，沿原始证据复核每一条结论。'
                '资讯、玩家反馈与运营假设，在同一工作区清晰区分。</p><div class="agent-capabilities">'
                '<span>任务驱动分析</span><span>只读 SQLite 工具</span><span>原始证据核验</span></div></div>',unsafe_allow_html=True)
            st.info("输入任务后才执行查询。资料为空时如实报告数据不足，不生成确定性结论。")
        with st.container(border=True):
            left,middle,right=st.columns([3,1,1],vertical_alignment="center")
            llm=left.checkbox("使用 LLM 规划工具与生成报告",value=False,key="agent_use_llm")
            left.caption("关闭时使用 Rule；开启并提交后才调用现有模型。")
            with middle.popover("执行设置",width="stretch"):
                maximum=st.number_input("最大工具调用次数（含证据验证）",min_value=2,max_value=12,value=8,key="agent_max_calls")
                st.caption("保留最终证据核验预算。当前仅支持单游戏；跨游戏任务会要求拆分。")
            if right.button("清空 Agent 对话",key="agent_clear",width="stretch"):
                st.session_state.pop("agent_runs",None)
                st.rerun()
        if not runs:
            _section("从一个任务开始", "QUICK START")
        examples_container = st.expander("示例任务 · 点击填入后提交") if runs else st.container()
        with examples_container, st.container(key="agent_examples"):
            for indices in ((0,1,2),(3,4)):
                cols=st.columns(len(indices))
                for col,index in zip(cols,indices):
                    label,query=EXAMPLES[index]
                    col.button(label+" ↗",key=f"agent_example_{index}",on_click=_fill,args=(query,),width="stretch",help=query)
            st.caption("跨游戏比较会进入澄清流程，当前需按游戏分别提交。快捷入口只填入任务，不自动发起付费请求。")
        for index,result in enumerate(runs):
            with st.chat_message("user"):
                st.markdown(f'<div class="agent-task"><div class="agent-task-label">YOUR TASK / {index+1:02d}</div><div class="agent-task-text">{html(result.user_task,settings)}</div></div>',unsafe_allow_html=True)
            with st.chat_message("assistant"):
                if index < len(runs)-1:
                    with st.expander(f"历史任务 {index+1} · {state(result.status)['label']}"):
                        show_result(result,settings,f"agent_{index}")
                else:
                    show_result(result,settings,f"agent_{index}")
        with st.container(key="agent_composer"):
            _section("继续一项情报任务" if runs else "定义你的分析任务", "TASK COMPOSER")
            a,b,c,d=st.columns([1,1,1.35,.8],vertical_alignment="bottom")
            a.selectbox("游戏",["CS2","Dota 2","PUBG","Apex Legends","Stardew Valley"],key="agent_compose_game")
            b.selectbox("时间范围",["最近24小时","最近7天","最近30天"],index=1,key="agent_compose_window")
            c.selectbox("分析目标",GOALS,key="agent_compose_goal")
            d.button("填入任务",on_click=_compose,key="agent_compose_fill",width="stretch")
            prompt=st.chat_input("输入游戏、时间窗口和分析目标…",key="agent_prompt",max_chars=2000)
            st.caption("每次独立执行；追问请保留游戏和时间范围。输入框不悬浮遮挡报告。")
        if prompt:
            with st.spinner("任务执行中 · 正在等待 Agent 返回实际执行轨迹…"):
                result=run_intelligence_agent(prompt,engine=engine,use_llm=llm,max_tool_calls=int(maximum),as_of=evaluation_time())
            st.session_state["agent_runs"]=[*runs[-3:],result]
            st.rerun()
