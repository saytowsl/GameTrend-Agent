"""Growth experiment cards, explicitly distinguish LLM output and rule suggestions."""

import logging

import streamlit as st

from services.dashboard_service import safe_text
from services.growth_idea_service import generate_game_growth_ideas
from analyzers.relevance_analyzer import assess_news_relevance
from services.llm_audit_service import recent_llm_calls
from utils.llm_client import llm_configuration_check
from services.workbench_service import WorkbenchError, data_revision, evaluation_time, load_window_items
from ui_pages.common import filters, original_item, query_key, saved_result, save_result, source_links, time_text

logger = logging.getLogger(__name__)


def render(frame, settings, engine):
    options = filters(frame, settings, "wb_growth", all_games=False)
    if st.button("刷新创意数据", key="wb_growth_refresh"):
        st.session_state.pop("wb_result_growth", None)
        st.rerun()
    try:
        records, truncated = load_window_items(engine, game=options["game"], window=options["window"], scope=options["scope"])
    except WorkbenchError as error:
        st.error(str(error))
        return
    st.caption(f"当前范围可用资料 {len(records)} 条 · 点击后才生成 · 不自动发帖、联系玩家或执行活动")
    if not records:
        st.info("当前筛选没有资讯或社区资料，证据不足，不能生成创意。")
        return
    if truncated:
        st.warning("资料查询达到条数上限，创意筛选不涵盖完整数据库。")
    reviews = [assess_news_relevance(row) for row in records]
    known_scores = [row.score for row in reviews if row.score is not None]
    st.caption(f"资讯相关性：{sum(known_scores)/len(known_scores):.1f}/100（仅已知项均值）" if known_scores else "资讯相关性：证据不足")
    st.caption(f"相关 {sum(row.status == 'relevant' for row in reviews)} 条 · 待人工确认 {sum(row.status == 'review' for row in reviews)} 条 · "
               f"低相关 {sum(row.status == 'low' for row in reviews)} 条（不参与核心热点和创意输入）")
    with st.expander("资讯相关性与原文"):
        for record, review in zip(records, reviews):
            st.text(safe_text(f"{record.title} · {review.category} · {review.status} · 相关性置信度 {review.confidence:.2f}\n" +
                             "；".join(review.reasons), settings))
    llm = st.checkbox("使用 LLM 补充洞察和生成方案", value=False, key="wb_growth_llm")
    st.caption("启用后点击生成才向配置的 LLM 发送资料，可能产生 API 费用；关闭时生成规则探索建议。")
    with st.expander("LLM 配置读取检查与最近调用"):
        try:
            check = llm_configuration_check(settings)
            st.text(" · ".join(f"{name}：{'已启用/读取' if present else '缺失/未启用'}" for name, present in check["fields"].items()))
            st.caption(check["notice"])
            st.caption("HTTP 401 请核对当前服务的 Key 有效性与权限、对应 Base URL、模型访问权限及环境变量覆盖；系统不会自动改写配置。")
            for call in recent_llm_calls(game=options["game"], is_mock=options["scope"] == "mock", engine=engine):
                st.text(f"{time_text(call.finished_at)}（上海） · {call.status} · {call.error_code or '无错误码'} · 证据 {len(call.evidence_urls)} 个")
        except Exception as error:
            logger.error("Growth configuration/audit display failed type=%s", type(error).__name__)
            st.warning("配置或调用历史暂时不可读，请核对环境变量与数据库。")
    signature = query_key("growth", options, data_revision(engine, frame), llm=llm)
    if st.button("生成/重新生成创意", key="wb_growth_generate", type="primary"):
        st.session_state.pop("wb_result_growth", None)
        try:
            with st.spinner("正在筛选证据并生成可审查的试验计划…"):
                report = generate_game_growth_ideas({"game_name": options["game"],
                    "window": options["window"], "data_scope": options["scope"],
                    "as_of": evaluation_time(), "idea_count": 6}, use_llm=llm,
                    allow_mock=options["scope"] == "mock", engine=engine)
            save_result("growth", signature, report)
        except Exception as error:
            logger.error("Growth page generation failed type=%s", type(error).__name__)
            st.error("创意生成暂时不可用，请检查配置与数据库后重试。")
    report = saved_result("growth", signature)
    if report is None:
        st.info("尚无当前筛选的创意。点击生成；打开页面或切换类别不会调用 LLM。")
        return
    if report.status not in {"success", "exploratory"} or report.result is None:
        message = safe_text("；".join(report.errors or ["当前条件没有可用创意。"]), settings)
        if report.status == "error":
            st.error(message)
        else:
            st.info(message)
        return
    result = report.result
    if result.is_mock:
        st.warning("模拟来源创意｜只用于流程演示，不能作为真实玩家或增长结论。")
    if result.generation_mode == "llm":
        st.success("LLM 生成方案｜已通过结构与证据校验，效果仍是待验证假设。")
    else:
        st.info("规则探索建议｜不是 LLM 成功输出；增长效果、基线和转化数字均未填写。")
    st.caption(f"创意生成模式：{'LLM 模式' if result.generation_mode == 'llm' else '规则模式'} · 所有方案均需先验证假设")
    if result.llm_error_code:
        st.error(safe_text(f"LLM 调用未成功：{result.llm_error_code}。当前显示的是规则模式探索选题，不是 LLM 成功输出。", settings))
    if result.llm_call:
        st.caption(f"模型状态：{result.llm_call.status} · 实际尝试：{result.llm_call.attempted} · "
                   f"状态保存：{'成功' if report.audit_saved else '未保存'} · 使用证据 {len(result.llm_call.evidence_urls)} 个")
        if result.llm_call.validation_issues:
            st.caption(safe_text("模型输出校验定位：" + "；".join(result.llm_call.validation_issues), settings))
    if result.context and result.context.quality_check:
        quality = result.context.quality_check
        st.caption("生成前检查：" + " · ".join(f"{key.split('_')[0]} {'满足' if value else '不足'}" for key, value in quality.conditions.items()))
        if quality.reasons:
            st.warning(f"数据不足：有 {len(quality.reasons)} 项证据限制；当前仅提供探索性假设，执行前需核验。")
            with st.expander("生成前质量检查依据"):
                for reason in quality.reasons:
                    st.text(safe_text(reason, settings))
    st.caption(safe_text(f"{report.game_name} · 热点候选 {report.hotspot_count} 个 · "
        f"玩家洞察状态：{report.player_insight_status} · 生成时间 {time_text(result.generated_at)}（上海）", settings))
    with st.expander("数据不足、回退与生成说明"):
        for warning in report.warnings:
            st.text(safe_text(warning, settings))
    groups = {kind: [row for row in result.ideas if row.idea_type == kind]
              for kind in ("内容运营", "活动运营", "用户增长")}
    for tab, (kind, ideas) in zip(st.tabs(list(groups)), groups.items()):
        with tab:
            if not ideas:
                st.info("当前没有该类别创意。")
            for idea_index, idea in enumerate(ideas):
                key = f"wb_growth_{kind}_{idea_index}"
                with st.container(border=True):
                    st.subheader(safe_text(idea.idea_title, settings))
                    st.caption(safe_text(f"{idea.idea_subtype} · 探索性自评 {idea.confidence:.2f}，非效果概率", settings))
                    st.text(safe_text(f"目标用户：{idea.target_audience}", settings))
                    st.text(safe_text(idea.problem, settings))
                    st.text(safe_text(idea.creative_solution, settings))
                    st.text(safe_text(idea.expected_effect, settings))
                    st.caption("玩家需求依据：真实反馈（仅输入样本）" if idea.player_need_basis == "real_feedback" else "玩家需求依据：假设，未声称真实玩家存在此需求")
                    st.text(safe_text(idea.assumption_notice, settings))
                    with st.expander("事实线索与假设"):
                        st.caption("以下仅为原文提供的事实线索，尚未独立核验；执行方案、需求与预期效果是待验证假设。")
                        for hot in result.context.selected_hotspots:
                            if hot.hotspot_id in idea.related_hotspots:
                                st.text(safe_text(f"资讯相关性：{hot.contextual_relevance_score if hot.contextual_relevance_score is not None else '待人工确认'} · "
                                    f"相关性置信度：{hot.relevance_confidence}", settings))
                                for article in hot.related_news:
                                    st.text(safe_text(f"原文标题：{article.title}", settings))
                    with st.expander("执行步骤与评价指标"):
                        for index, step in enumerate(idea.execution_steps, 1):
                            st.text(safe_text(f"{index}. {step.action}\n负责人：{step.owner}\n"
                                f"交付：{step.deliverable} · 时间：{step.timeframe}", settings))
                        st.dataframe([{label: safe_text(value, settings) for label, value in {
                            "指标": row.name, "计算口径": row.calculation,
                            "评估窗口": row.evaluation_window, "评估计划": row.evaluation_plan,
                        }.items()} for row in idea.success_metrics], hide_index=True, width="stretch")
                        st.caption("基线与目标值未设定；需要实际采集，不能当作已取得的增长效果。")
                    source_links(idea.evidence_urls, settings, prefix=key)
                    with st.expander("关联原始资料与风险"):
                        for hotspot in result.context.selected_hotspots:
                            if hotspot.hotspot_id not in idea.related_hotspots:
                                continue
                            st.text(safe_text(f"关联热点：{hotspot.hotspot_title} · ID {hotspot.hotspot_id}", settings))
                            for index, item in enumerate(hotspot.related_news):
                                original_item(item, settings, key=f"{key}_{hotspot.hotspot_id}_{index}")
                        needs = {row.need_id: row for row in result.context.selected_needs}
                        used_comments = set()
                        for need_id in idea.related_player_needs:
                            need = needs[need_id]
                            st.text(safe_text(f"需求：{need.text} · 评论 ID：{', '.join(need.comment_ids)}", settings))
                            if result.context.insight:
                                for comment in result.context.insight.input_comments:
                                    if comment.comment_id in need.comment_ids and comment.comment_id not in used_comments:
                                        used_comments.add(comment.comment_id)
                                        original_item(comment.original, settings, key=f"{key}_{comment.comment_id}")
                        for note in idea.risk_notes:
                            st.text(safe_text(note, settings))
                        st.caption(safe_text(idea.source_notice, settings))
