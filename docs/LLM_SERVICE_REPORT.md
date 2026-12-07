# 第三阶段任务一：LLM 服务层完善

日期：2026-12-07，Asia/Shanghai。本轮只完善 LLM 服务与新闻结构化分析，不开发完整 Agent，不修改现有 Key、Base URL、Model 或启用状态，不人工读取/输出密钥明文。

## 检查结论与修改文件

原共享客户端已支持连接复用、超时与有限 SDK 重试；原新闻分析器将 401/429/模型请求错误统一归为 `api_error`，并且原输出没有主要发现、事实和假设字段。本轮保留既有接口，新增严格入口并让旧新闻分析器复用统一执行流程。

| 文件 | 改动 |
| --- | --- |
| `services/llm_service.py` | 新增统一执行、分类错误、状态/耗时与严格新闻入口 `analyze_news()`；复用现有客户端，不叠加重试 |
| `analyzers/llm_schema.py` | 新增九字段 `StructuredNewsAnalysis`、严格 JSON、原文事实引文与 URL 白名单校验 |
| `analyzers/llm_analyzer.py` | 原接口通过统一服务执行；保留旧输出/错误码，增加精确错误类别及调用记录；新增 `analyze_game_news_structured()` |
| `utils/llm_client.py` | 调用记录增加模型、任务、耗时、HTTP 状态、错误类别、重试资格及最大尝试数；完整性检查不再解包密钥 |
| `config.py` | 增加字符串 Key 空白标准化，避免空白被视为有效配置；不修改任何实际配置值 |
| `tests/test_llm_service.py` | 62 个离线场景，包含 SDK 传输层重试与临时 SQLite 审计 |
| `README.md`、`docs/TEST_REPORT.md`、本报告 | 新接口、配置边界、异常与验收说明 |
| `docs/test-evidence/phase3-llm-service-2026-12-07.json` | 本轮真实九字段响应、执行状态及测试证据 |

没有修改采集器、热点算法、Dashboard 页面、玩家洞察或增长 Agent 的业务契约。原服务测试全部保留。

## 调用流程

```text
输入 Pydantic 校验 / 真实模拟隔离
→ 环境配置检查
→ 复用共享 OpenAI-compatible 客户端
→ SDK 超时与有限重试
→ 空响应/拒绝/未完成检查
→ 严格 JSON 与九字段 Pydantic 校验
→ 原文 facts 引文 + 全字段 URL 白名单检查
→ 返回明确成功或失败
→ 保存安全调用审计
```

建议调用：

```python
from services.llm_service import analyze_news

result = analyze_news(news_item)  # 默认保存 SQLite 调用审计
if result.status == "success":
    print(result.analysis.model_dump(mode="json"))
else:
    print(result.error_category, result.error_code, result.errors)
```

`news_item` 接受原 `ContentItem`、`NewsAnalysisInput` 或其字典。可用 `persist_audit=False` 仅返回调用元数据，或传 `engine` 使用指定 SQLite。`analyzers.llm_analyzer.analyze_game_news_structured()` 是同一严格服务的便捷入口。

原 `analyze_game_news()` / 批量接口继续使用旧 `GameNewsAnalysis`，显式 demo 仍只用于未启用、无 Key 或允许的模拟演示；API 失败不会变成 demo。**新严格入口不提供 demo：无 Key、未启用、模拟输入或调用失败均返回 `status=error`、`analysis=null`。** 新九字段服务没有被悄悄代入旧增长/洞察 Agent，因此不会破坏旧字段依赖。

## 结构化输出

九个字段全部必填；缺少某字段直接拒绝，有依据不足的列表允许为空，不强迫模型编造内容。

| 字段 | 类型与限制 |
| --- | --- |
| `summary` | 字符串，以“输入新闻提到：”归因 |
| `topic_category` | 现有十类热点类别枚举 |
| `key_findings` | 主要发现字符串列表，必须非空 |
| `player_concerns` | 列表，每项“可能：”；不代表实际玩家反馈 |
| `evidence_urls` | 精确等于提交给模型的输入链接，不增、不漏、不重复 |
| `facts` | 实际提交标题/正文的逐字片段，保留原文语言；可为空 |
| `hypotheses` | 列表，每项“假设：”；待进一步验证 |
| `uncertainty` | “不确定性：”说明证据和效果边界 |
| `growth_ideas` | 列表，每项“建议：”；不能提供编造的定量增长或保证效果 |

正文最多提交 16000 字符，截断明确提示，facts 不能引用未提交的尾部。事实引文允许空白标准化，但不能改写/翻译来绕过原文匹配。`facts` 只证明输入中出现过该说法，不证明新闻本身真实；主要发现的语义及建议可行性仍需人工审核。文本字段的外部 URL 同样检查，正文中注入的新链接不能扩张白名单。拒绝额外字段、重复 JSON 键、NaN/Infinity、非对象 JSON、代码围栏及超长输出，不自动修补结果。

## 配置、超时和异常

继续读取根目录 `.env` 与进程环境：`LLM_PROVIDER`、`LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`、`ENABLE_LLM`、`LLM_TIMEOUT_SECONDS`、`LLM_MAX_RETRIES`。进程变量优先，`.env.example` 只是模板，旧 `OPENAI_*` 不会替代当前 `LLM_*`。配置由进程缓存，修改后重启。未打开私有 `.env` 内容；仅比较文件大小、修改时间与 inode，前后一致。正常认证仅由现有 SDK 从运行时配置使用 Key，不打印、不保存到审计。

SDK 单独负责重试，服务层没有第二层循环。配置允许 0–3 次重试，最多 1–4 次传输尝试；每次请求受既有超时控制，超时不是包含重试等待的总任务期限。不会重试或修补结构/事实/证据校验失败的响应。`max_attempts` 为配置上限，不冒充实际请求次数；`retryable` 仅表示故障类别是否适合后续重试，不表示本次还会继续。

| 失败 | 新严格服务类别 / 错误码 | 行为 |
| --- | --- | --- |
| 未启用 / 无 Key / 模型缺失 | `configuration` / `llm_disabled`、`missing_api_key`、`configuration_error` | 阻止请求，无结果 |
| HTTP 401 | `authentication` / `authentication_failed` | 认证失败，不重试；提示核对 Key 与服务配套及权限 |
| HTTP 403 | `permission` / `permission_denied` | 权限失败，不重试 |
| HTTP 429 | `rate_limit` / `rate_limited` | 限流或额度不足，SDK 有限重试后明确失败 |
| 连接失败 | `network` / `connection_error` | SDK 有限重试，无伪成功 |
| 请求超时 | `timeout` / `timeout` | SDK 有限重试，无部分结论 |
| HTTP 400/404/422 | `model` / `model_error` | 模型、参数、路径或兼容性问题，不能断定都是模型不存在 |
| 服务 5xx | `provider` / `provider_error` | SDK 有限重试后返回错误 |
| 空/拒绝/未完成/不合格输出 | `output` / 对应错误码 | 不接受、不修补、不自动切 demo |

旧新闻接口保留 `api_error` 等旧码，但附 `error_category` 和 `llm_call` 给出精确类别与 HTTP 状态。其他原 Agent 的错误契约保持，不在本轮全量迁移。

每次严格新闻分析记录任务、模型、开始/结束、耗时、状态、HTTP 状态、安全错误码及实际发送的证据 URL；配置阻止时 URL 为空，因为没有提交模型。复用上一轮 SQLite `llm_call_audits`，不改表或原资讯。保存失败时 `audit_saved=False` 并附警告，不能声称已保存。原低层兼容接口返回元数据及日志，不额外自动写业务库。日志不含提示词、响应全文、Key、请求头或 SDK 错误正文。

## 验收结果

离线全量：`.venv/bin/python -B -m pytest -q -p no:cacheprovider --tb=short`，最终 **601 passed in 8.43s**。原 539 项保留，新增 62 项；不依赖真实 API。覆盖正常/空响应/非法 JSON/全部必填字段缺失、401/403/429/400/404/422/5xx、网络/超时、错误 URL、事实伪造与截断尾部、无 Key、模拟隔离、嵌套对象篡改、持久化失败、共享连接和配置优先级。SDK 传输使用本地 Mock：重试数为 2 时，401/404 各一次，429/500/超时最多三次，网络两次失败后第三次成功。

本轮真实验证为 **2026-12-07 15:10:43–15:10:48 上海时间**，使用现有 SQLite 的 `Counter-Strike 2 Update`，原模型 `deepseek-chat`、原 Base URL 与 Key。**成功返回全部九字段，九条 facts 引文及证据 URL 校验通过，耗时 4339ms，审计 ID 5，task_type=news_analysis。** 没有修改模型、地址、密钥或其他私有配置；本轮只做一次真实请求。历史 HTTP 401 本次未复现，401 路径由离线测试覆盖。

真实成功表示当前输入和服务当时可用，不等于所有模型/服务兼容或分析事实独立核验通过。OpenAI-compatible 需支持 Chat Completions 与 JSON object 响应格式；不支持时明确报告请求/模型错误。实际验证输出及状态见 [脱敏证据](test-evidence/phase3-llm-service-2026-12-07.json)。
