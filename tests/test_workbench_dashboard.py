"""Expanded dashboard acceptance: real temporary SQLite, offline service results and safe UI."""

from datetime import timedelta
import json
from unittest.mock import Mock

import pytest
from sqlalchemy import update

from analyzers.player_insight_analyzer import PlayerInsightResult, validate_player_insight_output
from database.models import ContentRecord
from services import ingestion_service, workbench_service
from services.player_insight_service import PlayerInsightReport
from tests.test_dashboard import NOW, element, open_page, workspace
from tests.test_player_insight_analyzer import comment, inputs, payload
from ui_pages import growth, insights


@pytest.fixture
def wb_workspace(workspace, monkeypatch):
    monkeypatch.setattr(workbench_service, "evaluation_time", lambda: NOW+timedelta(hours=1))
    monkeypatch.setattr(insights, "evaluation_time", lambda: NOW+timedelta(hours=1))
    monkeypatch.setattr(growth, "evaluation_time", lambda: NOW+timedelta(hours=1))
    return workspace


def add_comments(engine, *, mock=False, secret=""):
    rows = [comment("ui-one", "匹配等待时间长，希望增加状态说明。" + secret, is_mock=mock,
                    published=NOW-timedelta(hours=1)),
            comment("ui-two", "匹配等待仍然偏久，希望优化进度提示。", is_mock=mock,
                    published=NOW-timedelta(hours=1))]
    assert ingestion_service.save_content_items(rows, engine).inserted_count == 2
    selected = inputs(rows)
    analysis = validate_player_insight_output(payload(rows, ["negative", "neutral"]), selected)
    result = PlayerInsightResult(status="mock_analysis" if mock else "success", mode="llm", game_name="CS2",
        is_mock=mock, analysis=analysis, input_comments=selected, received_count=2)
    report = PlayerInsightReport(status=result.status, game_name="CS2", is_mock=mock,
                                 result=result, matched_count=2)
    return rows, report


def visible_text(at):
    return " ".join(str(node.value) for group in (at.text, at.caption, at.markdown, at.info, at.warning, at.error,
                                                   at.subheader, at.success) for node in group)


def test_ranking_reads_sqlite_scores_and_supports_game_window_category_scope(wb_workspace):
    at = open_page("hotspots")
    assert not at.exception and not at.error
    assert len(at.dataframe[0].value) == 3
    assert {"热点名称", "游戏", "分类", "综合评分", "可靠性", "趋势", "一致性", "相关性"}.issubset(at.dataframe[0].value)
    assert set(at.dataframe[0].value["趋势"]) == {"证据不足"}
    element(at.selectbox, "wb_rank_game").set_value("CS2").run()
    assert len(at.dataframe[0].value) == 1
    element(at.selectbox, "wb_rank_topic").set_value("其他").run()
    assert not at.exception and any("没有热点候选" in message.value for message in at.info)
    element(at.selectbox, "wb_rank_topic").set_value("全部类别").run()
    element(at.selectbox, "wb_rank_scope").set_value("模拟数据").run()
    element(at.selectbox, "wb_rank_window").set_value("最近30天").run()
    assert not at.exception and len(at.dataframe[0].value) > 0
    assert set(at.dataframe[0].value["数据性质"]) == {"模拟"}
    assert any("模拟数据" in message.value for message in at.warning)


def test_trend_plot_uses_actual_record_counts_and_literal_evidence_warning(wb_workspace):
    engine, _, _ = wb_workspace
    data = workbench_service.load_trend_view(engine, game=None, window="7d", scope="real")
    assert sum(point.count for point in data.points) == len(data.records) == 3
    at = open_page("trends")
    assert not at.exception and len(at.get("plotly_chart")) == 1
    assert any("热度证据不足" in message.value for message in at.warning)
    element(at.selectbox, "wb_trend_game").set_value("CS2").run()
    element(at.selectbox, "wb_trend_topic").set_value("版本更新").run()
    assert not at.exception and len(at.get("plotly_chart")) == 1
    element(at.selectbox, "wb_trend_scope").set_value("模拟数据").run()
    assert any("模拟数据" in message.value for message in at.warning)
    assert "不是玩家讨论量" in visible_text(at)


def test_real_insight_empty_state_is_not_replaced_by_mock_or_automatic_llm(wb_workspace, monkeypatch):
    worker = Mock(side_effect=AssertionError("page load must not invoke a model"))
    monkeypatch.setattr(insights, "analyze_stored_player_insights", worker)
    at = open_page("insights")
    assert not at.exception and any("数据不足" in message.value for message in at.info)
    worker.assert_not_called()


def test_insight_is_user_triggered_shows_counts_and_original_references(wb_workspace, monkeypatch):
    engine, _, _ = wb_workspace
    rows, report = add_comments(engine)
    worker = Mock(return_value=report)
    monkeypatch.setattr(insights, "analyze_stored_player_insights", worker)
    at = open_page("insights")
    worker.assert_not_called()
    element(at.button, "wb_insight_run").click().run()
    assert not at.exception and not at.error and at.success
    worker.assert_called_once()
    assert worker.call_args.kwargs["engine"] is engine
    assert len(at.get("plotly_chart")) == 1
    spec = json.loads(at.get("plotly_chart")[0].proto.spec)
    assert spec["data"][0]["values"] == [0, 1, 1]
    element(at.button, "wb_insight_ref_pain_points_0").click().run()
    assert not at.exception and rows[0].content in visible_text(at)
    assert "对应原始评论" in visible_text(at)
    assert worker.call_count == 1


def test_insight_filters_data_revision_and_refresh_do_not_reuse_stale_results(wb_workspace, monkeypatch):
    engine, _, _ = wb_workspace
    _, report = add_comments(engine)
    worker = Mock(return_value=report)
    monkeypatch.setattr(insights, "analyze_stored_player_insights", worker)
    at = open_page("insights")
    element(at.button, "wb_insight_run").click().run()
    assert len(at.get("plotly_chart")) == 1
    with engine.begin() as connection:
        connection.execute(update(ContentRecord).where(ContentRecord.external_id == "ui-one").values(content="已编辑的原文，希望改进。"))
    at.run()
    assert not at.exception and len(at.get("plotly_chart")) == 0
    assert worker.call_count == 1
    element(at.button, "wb_insight_run").click().run()
    element(at.button, "refresh_dashboard").click().run()
    assert not at.exception and len(at.get("plotly_chart")) == 0
    element(at.selectbox, "wb_insight_game").set_value("Dota 2").run()
    assert len(at.get("plotly_chart")) == 0 and any("数据不足" in message.value for message in at.info)


def test_insight_failure_and_mock_banner_and_secret_redaction(wb_workspace, monkeypatch):
    engine, settings, _ = wb_workspace
    secret = settings.llm_api_key.get_secret_value()
    _, report = add_comments(engine, secret=secret)
    worker = Mock(return_value=report)
    monkeypatch.setattr(insights, "analyze_stored_player_insights", worker)
    at = open_page("insights")
    element(at.button, "wb_insight_run").click().run()
    assert secret not in visible_text(at)
    element(at.selectbox, "wb_insight_scope").set_value("模拟数据").run()
    assert len(at.get("plotly_chart")) == 0 and any("模拟数据" in message.value for message in at.warning)
    worker.side_effect = RuntimeError(secret)
    element(at.button, "wb_insight_run").click().run()
    assert not at.exception and at.error and secret not in visible_text(at)


def test_growth_generate_regenerate_and_types_use_current_sqlite(wb_workspace, monkeypatch):
    native = growth.generate_game_growth_ideas
    worker = Mock(wraps=native)
    monkeypatch.setattr(growth, "generate_game_growth_ideas", worker)
    at = open_page("growth")
    worker.assert_not_called()
    element(at.button, "wb_growth_generate").click().run()
    assert not at.exception and not at.error
    assert [tab.label for tab in at.tabs] == ["内容运营", "活动运营", "用户增长"]
    assert len(at.dataframe) == 6  # Each idea exposes two measurable indicators.
    assert "规则探索建议" in visible_text(at)
    assert "执行步骤与评价指标" in " ".join(node.label for node in at.expander)
    assert "基线与目标值未设定" in visible_text(at)
    element(at.button, "wb_growth_generate").click().run()
    assert worker.call_count == 2
    assert worker.call_args.kwargs["use_llm"] is False
    element(at.selectbox, "wb_growth_game").set_value("Dota 2").run()
    assert len(at.tabs) == 0 and "尚无当前筛选的创意" in visible_text(at)
    element(at.button, "refresh_dashboard").click().run()
    assert len(at.tabs) == 0


def test_growth_llm_error_preserves_rules_label_and_mock_scope(wb_workspace, monkeypatch):
    from agents import growth_idea_agent
    from config import Settings
    monkeypatch.setattr(growth_idea_agent, "get_settings", lambda: Settings())
    at = open_page("growth")
    element(at.checkbox, "wb_growth_llm").check().run()
    assert not at.tabs
    element(at.button, "wb_growth_generate").click().run()
    assert not at.exception and "规则探索建议" in visible_text(at)
    assert "llm_unavailable" in visible_text(at)
    element(at.selectbox, "wb_growth_scope").set_value("模拟数据").run()
    element(at.selectbox, "wb_growth_window").set_value("最近30天").run()
    element(at.checkbox, "wb_growth_llm").uncheck().run()
    element(at.button, "wb_growth_generate").click().run()
    assert not at.exception and any("模拟来源创意" in message.value for message in at.warning)


def test_new_page_query_errors_are_safe(wb_workspace, monkeypatch):
    from ui_pages import hotspots
    from services.workbench_service import WorkbenchError
    monkeypatch.setattr(hotspots, "load_hotspot_report", Mock(side_effect=WorkbenchError("热点读取失败，请重试。")))
    at = open_page("hotspots")
    assert not at.exception and at.error


def test_revision_detects_same_count_edits_and_trend_sources_remain_explicit(wb_workspace):
    engine, _, _ = wb_workspace
    from services.dashboard_service import load_dashboard_data
    old = load_dashboard_data(engine)
    first = workbench_service.data_revision(engine, old)
    changed = old.copy()
    changed.loc[0, "content"] = "updated without changing count"
    assert first != workbench_service.data_revision(engine, changed)
    trend = workbench_service.load_trend_view(engine, game=None, window="30d", scope="mock")
    assert trend.is_mock and all(item.is_mock for item in trend.records)
    assert sum(point.count for point in trend.points) == len(trend.records)


def test_mock_insight_chart_keeps_simulation_marker_after_api_response(wb_workspace, monkeypatch):
    engine, _, _ = wb_workspace
    _, report = add_comments(engine, mock=True)
    worker = Mock(return_value=report)
    monkeypatch.setattr(insights, "analyze_stored_player_insights", worker)
    at = open_page("insights")
    element(at.selectbox, "wb_insight_scope").set_value("模拟数据").run()
    element(at.button, "wb_insight_run").click().run()
    assert not at.exception and len(at.get("plotly_chart")) == 1
    assert any("模拟分析" in message.value for message in at.warning)
    assert worker.call_args.kwargs["allow_mock"] is True


def test_llm_growth_success_is_labelled_separately_and_requires_generate_click(wb_workspace, monkeypatch):
    from agents.growth_idea_agent import GrowthIdeaResult
    from services.growth_idea_service import GrowthIdeaReport
    engine, _, _ = wb_workspace
    native = growth.generate_game_growth_ideas({"game_name": "CS2", "as_of": NOW+timedelta(hours=1)}, engine=engine)
    result = GrowthIdeaResult(status="success", generation_mode="llm", game_name="CS2", is_mock=False,
        output=native.result.output, context=native.result.context)
    mock_report = GrowthIdeaReport(status="success", game_name="CS2", is_mock=False, result=result)
    worker = Mock(return_value=mock_report)
    monkeypatch.setattr(growth, "generate_game_growth_ideas", worker)
    at = open_page("growth")
    element(at.checkbox, "wb_growth_llm").check().run()
    worker.assert_not_called()
    element(at.button, "wb_growth_generate").click().run()
    assert not at.exception and any("LLM 生成方案" in message.value for message in at.success)
    assert worker.call_args.kwargs["use_llm"] is True
    assert not any("不是 LLM 成功输出" in message.value for message in at.info)


def test_growth_unexpected_failure_does_not_keep_prior_success_or_expose_key(wb_workspace, monkeypatch):
    _, settings, _ = wb_workspace
    at = open_page("growth")
    element(at.button, "wb_growth_generate").click().run()
    assert at.tabs
    monkeypatch.setattr(growth, "generate_game_growth_ideas", Mock(side_effect=RuntimeError(settings.llm_api_key.get_secret_value())))
    element(at.button, "wb_growth_generate").click().run()
    assert not at.exception and at.error and not at.tabs
    assert settings.llm_api_key.get_secret_value() not in visible_text(at)
