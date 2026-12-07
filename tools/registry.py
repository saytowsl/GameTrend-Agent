"""Explicit registry, schema validation and bounded per-run evidence state."""

from dataclasses import dataclass, field
import json
import logging
import re
from collections.abc import Callable

from pydantic import BaseModel
from sqlalchemy.engine import Engine

from agents.intelligence_models import Evidence, TaskPlan, ToolError, ToolQuery, ToolResult, WINDOWS

logger = logging.getLogger(__name__)


@dataclass
class ToolContext:
    engine: Engine
    plan: TaskPlan
    evidence: dict[str, Evidence] = field(default_factory=dict)
    queries: dict[str, dict] = field(default_factory=dict)
    attempts: dict[str, list[ToolResult]] = field(default_factory=dict)
    prevent_duplicates: bool = False


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    arguments_model: type[BaseModel]
    result_model: type[BaseModel]
    handler: Callable[[BaseModel, ToolContext], ToolResult]


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec):
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,49}", spec.name) or spec.name in self._tools:
            raise ValueError("工具名称无效或重复注册")
        self._tools[spec.name] = spec

    def catalog(self) -> list[dict]:
        return [{"name": spec.name, "description": spec.description,
                 "parameters": spec.arguments_model.model_json_schema(),
                 "result": spec.result_model.model_json_schema()} for spec in self._tools.values()]

    def contains(self, name: str) -> bool:
        return name in self._tools

    def execute(self, name: str, arguments: dict, context: ToolContext) -> ToolResult:
        def fail(code, message):
            logger.warning("Agent tool rejected code=%s", code)
            return ToolResult(tool_name=name, status="error", errors=[ToolError(code=code, message=message)])
        spec = self._tools.get(name)
        if spec is None:
            return fail("unregistered_tool", "拒绝调用未注册工具。")
        try:
            options = spec.arguments_model.model_validate(arguments)
        except Exception:
            return fail("invalid_arguments", "工具参数不符合注册结构。")
        if isinstance(options, ToolQuery) and (options.game_name != context.plan.game_name or options.window != context.plan.window):
            return fail("scope_mismatch", "工具不得改变用户任务的游戏或时间范围。")
        if context.prevent_duplicates and name in context.plan.forbidden_tools:
            return fail("tool_not_permitted", "该工具不属于本任务的必要或可选工具，未执行。")
        key = name+":"+json.dumps(options.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
        previous = context.attempts.get(key, [])
        if context.prevent_duplicates and name != "verify_evidence" and previous:
            retryable = previous[-1].status == "error" and any(error.code == "tool_timeout" for error in previous[-1].errors)
            if not retryable or len(previous) >= 2:
                return fail("duplicate_call", "相同查询没有新证据，已阻止重复执行；只有超时允许重试一次。")
        try:
            raw = spec.handler(options, context)
            result = ToolResult.model_validate(raw.model_dump())
            if result.tool_name != name:
                raise ValueError("wrong tool result")
            if result.status != "error":
                result.data = spec.result_model.model_validate(result.data).model_dump(mode="json")
            for item in result.evidence:
                if (item.is_mock or item.game_name != context.plan.game_name
                        or not context.plan.as_of-WINDOWS[context.plan.window] <= item.published_at <= context.plan.as_of
                        or item.collected_at > context.plan.as_of):
                    raise ValueError("evidence scope mismatch")
                previous = context.evidence.get(item.evidence_id)
                if previous is not None and previous != item:
                    raise ValueError("evidence identity conflict")
            if result.status == "error" and result.evidence:
                raise ValueError("failed tool cannot contribute evidence")
            context.evidence.update({item.evidence_id: item for item in result.evidence})
            if name != "verify_evidence":
                context.attempts.setdefault(key, []).append(result)
            logger.info("Agent tool executed name=%s status=%s evidence_count=%s", name, result.status, len(result.evidence))
            return result
        except Exception as error:
            logger.error("Agent tool failed name=%s type=%s", name, type(error).__name__)
            result = fail("tool_timeout" if isinstance(error, TimeoutError) else "tool_execution_error", "工具执行或返回结构校验失败，未使用该结果。")
            context.attempts.setdefault(key, []).append(result)
            return result
