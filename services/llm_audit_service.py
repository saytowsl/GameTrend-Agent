"""Persist safe model-call metadata without changing any collected content."""

import logging

from database.db import get_engine
from database.models import LLMCallRecord
from sqlalchemy import select
from sqlalchemy.orm import Session

from utils.llm_client import LLMCallState

logger = logging.getLogger(__name__)


def save_llm_call(state: LLMCallState, *, game: str, is_mock: bool, task="growth", engine=None) -> int | None:
    try:
        checked = LLMCallState.model_validate(state.model_dump())
        active = engine if engine is not None else get_engine()
        LLMCallRecord.__table__.create(bind=active, checkfirst=True)
        with Session(active) as session, session.begin():
            row = LLMCallRecord(task=task, game_name=game, is_mock=is_mock,
                state_json=checked.model_dump_json(), generated_at=checked.finished_at)
            session.add(row)
            session.flush()
            return row.id
    except Exception as error:
        logger.error("LLM audit persistence failed type=%s", type(error).__name__)
        return None


def recent_llm_calls(*, game: str, is_mock: bool, engine=None) -> list[LLMCallState]:
    try:
        active = engine if engine is not None else get_engine()
        # No schema mutations on page load; an unused audit table simply has no history.
        from sqlalchemy import inspect
        if not inspect(active).has_table(LLMCallRecord.__tablename__):
            return []
        with Session(active) as session:
            payloads = session.scalars(select(LLMCallRecord.state_json).where(
                LLMCallRecord.game_name == game, LLMCallRecord.is_mock == is_mock,
                LLMCallRecord.task == "growth").order_by(LLMCallRecord.id.desc()).limit(5)).all()
            return [LLMCallState.model_validate_json(payload) for payload in payloads]
    except Exception as error:
        logger.error("LLM audit query failed type=%s", type(error).__name__)
        raise RuntimeError("模型调用历史暂时无法读取，请检查数据库。") from None
