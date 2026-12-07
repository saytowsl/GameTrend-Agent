"""Third review: relevance, evidence gates and explicit, durable LLM outcomes (offline)."""

from datetime import timedelta
import json
from types import SimpleNamespace

from openai import APIStatusError
from pydantic import ValidationError
import pytest
from sqlalchemy import select

from agents.growth_idea_agent import _messages, _rule_ideas, generate_growth_ideas, prepare_growth_context, validate_growth_output
from analyzers.relevance_analyzer import assess_news_relevance
from config import Settings
from database.db import get_session
from database.models import ContentRecord, LLMCallRecord
from services.growth_idea_service import generate_game_growth_ideas
from services.hotspot_service import _build_hotspot, analyze_hotspots
from services.llm_audit_service import recent_llm_calls
from tests.test_growth_idea_agent import NOW, hotspot, insight_result, reply, sdk
from tests.test_growth_idea_service import engine, record
from tests.test_hotspot_analyzer import item
from tests.test_dashboard import element, open_page, workspace
from utils.llm_client import llm_configuration_check


@pytest.mark.parametrize("title,body,category", [
    ("CS2 patch notes", "CS2 gameplay update fixes matchmaking crashes and changes maps.", "游戏版本更新"),
    ("CS2 限时活动", "CS2 游戏活动提供奖励和新玩法，让玩家参与地图挑战。", "游戏活动"),
    ("CS2 Tournament", "CS2 championship teams follow the tournament schedule and play matches.", "游戏赛事"),
    ("CS2 weapon changes", "CS2 weapon mechanics and gameplay receive changes.", "游戏角色或装备"),
    ("CS2 balance", "CS2 balance changes adjust ranked matches and gameplay mechanics.", "游戏平衡性"),
    ("CS2 matchmaking feedback", "Players report CS2 matchmaking delays in ranked matches.", "玩家体验"),
    ("CS2 community custom games", "CS2 community teams play custom matches with event rewards.", "游戏社区运营"),
    ("В CS2 вышел патч", "Патч CS2 изменяет игровые механики, исправляет ошибки карты и баланс оружия.", "游戏版本更新"),
])
def test_contextual_game_news_including_russian(title, body, category):
    result = assess_news_relevance(item(title=title, content=body))
    assert result.status == "relevant" and result.score >= 65
    assert result.category == category and result.evidence_spans


@pytest.mark.parametrize("title,body", [
    ("Counter-Strike real knife sale", "A real knife collection is sold for cash, unrelated to gameplay."),
    ("Гейб хотел продать настоящий нож из Counter-Strike", "Речь о продаже настоящего ножа, а не игровых механик."),
    ("房产交易新闻", "房产成交量变化，与游戏无关。"),
    ("Stardew Valley Merchandise Spotlight", "Merchandise with a short CS2 patch note in its footer."),
])
def test_primary_intent_overrides_game_name_and_incidental_patch_keyword(title, body):
    result = assess_news_relevance(item(title=title, content=body))
    assert result.status == "low" and result.score <= 25 and not result.core_eligible


def test_game_metadata_or_single_keyword_does_not_prove_relevance():
    review = assess_news_relevance(item(title="CS2 Update", content="Financial outlook and general corporate reporting."))
    assert review.status == "review" and review.score is None
    assert "待人工确认" in review.reasons[0]
    foreign = assess_news_relevance(item(title="新しいお知らせ", content="詳しい情報は後日お知らせします。"))
    assert foreign.status == "review"  # Unknown language is not automatically unrelated.


def test_industry_interview_is_not_automatically_a_gameplay_update():
    result = assess_news_relevance(item(title="CS2 developer interview", content="CS2 developer discusses the industry and career history."))
    assert result.status == "review" and result.category == "游戏行业动态"


def test_low_relevance_preserved_in_report_but_excluded_from_core_and_growth(engine):
    raw = item(title="CS2 real knife sale", content="The real knife sale is a physical goods transaction.", published=NOW-timedelta(hours=1))
    with get_session(engine) as session:
        session.add(record(raw))
    report = analyze_hotspots({"as_of": NOW}, engine=engine)
    assert report.input_count == len(report.hotspots) == 1
    hot = report.hotspots[0]
    assert not hot.core_eligible and hot.related_news[0].content == raw.content
    assert hot.evidence_urls == [str(raw.source_url)]
    ideas = generate_game_growth_ideas({"game_name": "CS2", "as_of": NOW}, engine=engine)
    assert ideas.status == "insufficient_data" and not ideas.result.ideas
    assert any("低相关性" in error for error in ideas.errors)
    with get_session(engine) as session:
        assert session.scalar(select(ContentRecord.title)) == raw.title


def test_single_valid_news_needs_no_player_heat_to_offer_hypotheses():
    result = generate_growth_ideas([hotspot()])
    assert result.status == "exploratory" and result.context.quality_check.exploratory_only
    assert result.context.quality_check.conditions["A_valid_hotspot"]
    assert not result.context.quality_check.has_real_player_feedback
    assert result.context.selected_hotspots[0].reviewed_score.information_value_score is None
    assert all(idea.player_need_basis == "hypothesis" and idea.assumption_notice.startswith("假设：") for idea in result.ideas)
    assert any("单条或单来源" in reason for reason in result.context.quality_check.reasons)


def test_missing_body_is_evidence_insufficiency_not_six_arbitrary_plans():
    raw = item(title="CS2 Update", content="", published=NOW-timedelta(hours=1))
    hot = _build_hotspot([raw], window="7d", as_of=NOW, event_candidate=False, snapshots=[], use_llm_classification=False)
    assert generate_growth_ideas([hot]).status == "insufficient_data"


def test_legacy_score_and_caller_eligibility_cannot_bypass_evidence_gate():
    hot = hotspot().model_copy(update={"total_score": 100})
    assert generate_growth_ideas([hot], min_score=20).status == "insufficient_data"
    raw = item(title="CS2 real knife sale", content="Physical goods transaction for a real knife.")
    low = _build_hotspot([raw], window="7d", as_of=NOW, event_candidate=False, snapshots=[], use_llm_classification=False)
    assert generate_growth_ideas([low.model_copy(update={"core_eligible": True})]).status == "insufficient_data"


def test_missing_real_feedback_cannot_be_claimed_or_replaced_with_mock():
    for context in (prepare_growth_context([hotspot()]), prepare_growth_context([hotspot(mock=True)], insight_result(mock=True))):
        output = _rule_ideas(context, 6)
        output["ideas"][0]["player_need_basis"] = "real_feedback"
        with pytest.raises(ValidationError, match="真实玩家需求"):
            validate_growth_output(output, context)
    context = prepare_growth_context([hotspot()])
    output = _rule_ideas(context, 6)
    output["ideas"][0]["problem"] = "输入线索：玩家普遍要求增加新角色。"
    with pytest.raises(ValidationError, match="假设"):
        validate_growth_output(output, context)


def test_hypothetical_need_text_is_not_a_real_comment_reference():
    context = prepare_growth_context([hotspot()])
    output = _rule_ideas(context, 6)
    output["ideas"][0]["related_player_needs"] = ["假设：玩家需要新手导览"]
    with pytest.raises(ValidationError, match="未提供"):
        validate_growth_output(output, context)
    document = _messages(context, 6)
    assert "player_needs 为空时必须为 []" in document[0]["content"]


def test_validation_diagnostics_never_log_unknown_model_field_names(sdk, caplog):
    raw = _rule_ideas(prepare_growth_context([hotspot()]), 6)
    raw["ideas"][0]["secret-as-field-do-not-log"] = "sensitive"
    sdk[1].chat.completions.create.return_value = reply(raw)
    result = generate_growth_ideas([hotspot()], use_llm=True)
    assert result.llm_call.response_received and result.llm_call.status == "failed"
    assert any("<field>" in issue for issue in result.llm_call.validation_issues)
    assert "secret-as-field-do-not-log" not in result.model_dump_json() + caplog.text


def test_idea_urls_are_checked_against_each_idea_input():
    context = prepare_growth_context([hotspot()])
    output = _rule_ideas(context, 6)
    output["ideas"][0]["evidence_urls"] = ["https://invented.invalid/evidence"]
    with pytest.raises(ValidationError, match="证据链接"):
        validate_growth_output(output, context)


def test_explicit_absence_of_verified_effects_is_not_a_positive_growth_claim():
    context = prepare_growth_context([hotspot()])
    output = _rule_ideas(context, 6)
    output["ideas"][0]["expected_effect"] = "假设：方案可能改善理解，但无已验证数据支持。"
    assert validate_growth_output(output, context).ideas[0].evidence_level == "exploratory"
    output["ideas"][0]["expected_effect"] += "不过此方案已实现增长。"
    with pytest.raises(ValidationError, match="不得将"):
        validate_growth_output(output, context)


def test_all_related_articles_are_sent_not_only_first_three():
    rows = [item(title=f"CS2 patch {i}", external_id=f"article-{i}", published=NOW-timedelta(hours=1)) for i in range(4)]
    hot = _build_hotspot(rows, window="7d", as_of=NOW, event_candidate=True, snapshots=[], use_llm_classification=False)
    context = prepare_growth_context([hot])
    doc = json.loads(_messages(context, 6)[1]["content"])
    assert len(doc["hotspots"][0]["articles"]) == 4
    assert set(row["source_url"] for row in doc["hotspots"][0]["articles"]) == set(hot.evidence_urls)
    assert "total_score" not in doc["hotspots"][0]
    assert doc["quality_check"]["exploratory_only"]


def test_llm_auth_failure_has_durable_failed_status_and_explicit_rule_fallback(engine, sdk):
    raw = item(published=NOW-timedelta(hours=1))
    with get_session(engine) as session:
        session.add(record(raw))
    request = SimpleNamespace(headers={}, url="https://test.invalid", method="POST")
    sdk[1].chat.completions.create.side_effect = APIStatusError("do-not-log-this-secret",
        response=SimpleNamespace(status_code=401, headers={}, request=request, history=[], next_request=None), body={"secret": "do-not-log-this-secret"})
    report = generate_game_growth_ideas({"game_name": "CS2", "as_of": NOW}, use_llm=True, engine=engine)
    assert report.result.llm_error_code == "http_401" and report.result.generation_mode == "rules"
    assert report.result.llm_call.status == "failed" and report.result.llm_call.attempted
    assert report.audit_saved and len(report.audit_ids) == 1
    calls = recent_llm_calls(game="CS2", is_mock=False, engine=engine)
    assert calls[0].error_code == "http_401" and calls[0].evidence_urls == [raw.source_url]
    assert calls[0].finished_at >= calls[0].started_at
    assert recent_llm_calls(game="CS2", is_mock=True, engine=engine) == []
    assert "do-not-log-this-secret" not in report.model_dump_json()


def test_invalid_llm_schema_is_never_success_and_audited(engine, sdk):
    with get_session(engine) as session:
        session.add(record(item(published=NOW-timedelta(hours=1))))
    sdk[1].chat.completions.create.return_value = reply({"ideas": [{"made_up": "output"}]})
    report = generate_game_growth_ideas({"game_name": "CS2", "as_of": NOW}, use_llm=True, engine=engine)
    assert report.status == "exploratory" and report.result.generation_mode == "rules"
    assert report.result.llm_call.status == "failed"
    assert recent_llm_calls(game="CS2", is_mock=False, engine=engine)[0].error_code == "invalid_output_or_api_error"


def test_validated_llm_success_persists_only_safe_call_metadata(engine, sdk):
    with get_session(engine) as session:
        session.add(record(item(published=NOW-timedelta(hours=1))))
    rows = analyze_hotspots({"as_of": NOW}, engine=engine).hotspots
    sdk[1].chat.completions.create.return_value = reply(_rule_ideas(prepare_growth_context(rows), 6))
    report = generate_game_growth_ideas({"game_name": "CS2", "as_of": NOW}, use_llm=True, engine=engine)
    assert report.status == "success" and report.result.llm_call.status == "success"
    assert sdk[0].call_count == 1
    with get_session(engine) as session:
        payload = session.scalar(select(LLMCallRecord.state_json))
    assert "growth-test-key-not-real" not in payload and "Authorization" not in payload
    assert json.loads(payload)["evidence_urls"] == rows[0].evidence_urls


def test_configuration_missing_key_blocks_request_and_persists_block(engine, monkeypatch):
    from agents import growth_idea_agent
    monkeypatch.setattr(growth_idea_agent, "get_settings", lambda: Settings())
    with get_session(engine) as session:
        session.add(record(item(published=NOW-timedelta(hours=1))))
    report = generate_game_growth_ideas({"game_name": "CS2", "as_of": NOW}, engine=engine, use_llm=True)
    assert report.result.llm_call.status == "blocked" and not report.result.llm_call.attempted
    assert report.result.llm_call.evidence_urls == []
    assert report.audit_saved
    check = llm_configuration_check(Settings())
    assert not check["ready"] and {"ENABLE_LLM", "LLM_API_KEY", "LLM_MODEL"}.issubset(check["missing_fields"])
    assert "secret" not in json.dumps(check)


def test_audit_write_failure_does_not_claim_persisted_or_hide_llm_failure(engine, sdk, monkeypatch):
    from services import growth_idea_service
    with get_session(engine) as session:
        session.add(record(item(published=NOW-timedelta(hours=1))))
    sdk[1].chat.completions.create.return_value = reply({})
    monkeypatch.setattr(growth_idea_service, "save_llm_call", lambda *args, **kwargs: None)
    report = generate_game_growth_ideas({"game_name": "CS2", "as_of": NOW}, use_llm=True, engine=engine)
    assert not report.audit_saved and report.result.llm_call.status == "failed"
    assert any("未成功保存" in warning for warning in report.warnings)


def test_real_and_simulated_inputs_remain_isolated():
    assert generate_growth_ideas([hotspot(), hotspot(mock=True)], allow_mock=True).status == "error"
    result = generate_growth_ideas([hotspot(mock=True)], allow_mock=True)
    assert result.is_mock and all(idea.is_mock_source for idea in result.ideas)
    assert all(idea.player_need_basis == "hypothesis" for idea in result.ideas)


def test_core_page_omits_low_items_but_keeps_exclusion_evidence(workspace, monkeypatch):
    from services import workbench_service
    monkeypatch.setattr(workbench_service, "evaluation_time", lambda: NOW)
    engine, _, _ = workspace
    low = item(title="CS2 real knife sale", content="The proposed real knife sale concerns physical goods.",
               external_id="low-page", published=NOW-timedelta(hours=1))
    with get_session(engine) as session:
        session.add(record(low))
    page = open_page("hotspots")
    assert not page.exception
    assert low.title not in set(page.dataframe[0].value["热点名称"])
    assert "相关性置信度" in page.dataframe[0].value
    assert any("低相关性候选" in message.value for message in page.warning)
    assert any("低相关性资讯与排除依据" in block.label for block in page.expander)


def test_growth_page_quality_hypotheses_mode_and_trend_title(workspace, monkeypatch):
    from services import workbench_service
    from ui_pages import growth
    monkeypatch.setattr(workbench_service, "evaluation_time", lambda: NOW)
    monkeypatch.setattr(growth, "evaluation_time", lambda: NOW)
    page = open_page("growth")
    element(page.button, "wb_growth_generate").click().run()
    assert not page.exception
    text = " ".join(str(node.value) for group in (page.caption, page.text, page.warning) for node in group)
    assert "资讯相关性" in text and "创意生成模式：规则模式" in text and "生成前检查" in text
    assert "需求依据：假设" in text and "假设：" in text
    assert any(block.label == "事实线索与假设" for block in page.expander)
    trend = open_page("trends")
    assert not trend.exception
    spec = json.loads(trend.get("plotly_chart")[0].proto.spec)
    assert spec["layout"]["title"]["text"] == "资讯发布数量"
