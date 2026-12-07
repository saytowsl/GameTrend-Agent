# Agent 专项优化报告

日期：2026-12-07（Asia/Shanghai）。本轮只修改已有 Agent 决策、执行、证据契约和展示适配，没有重写采集、热点评分或数据库。真实 LLM 在线调用未执行，API Key、Base URL、Model 配置未修改。

## 1. 检查范围与根因

当前仓库的实现集中在 `agents/intelligence_agent.py`、`agents/intelligence_models.py`、`tools/registry.py` 和 `tools/game_tools.py`；不存在 Prompt 中列举的 `planner.py`、`task_router.py`、`game_trend_agent.py`。本次直接修改实际调用路径，没有为了文件名拆分整个 Agent。

检查了原有 40 条人工任务、规则 32 条和 Mock 40 条全部输出、评分及工具轨迹；旧轨迹保留在 [优化前记录](test-evidence/agent-evaluation-2026-12-07/)。

| 问题 | 根因 | 本次处理 |
| --- | --- | --- |
| 资讯、趋势、核验被路由成综合 | 原 Goal 只有六项，未命中就默认综合；“关注”与“玩家”边界词混用 | 增加三种单项意图；先确定请求的交付目标，再映射有限工具集合；负面约束不自动成为分析目标 |
| Mock/真实 LLM 报告出现规则模式文字 | `release()`复用规则报告的 limitations | 增加独立运行元数据，界面读取 `run_mode`；发布时按真实决策路径生成说明 |
| T39 用新闻推断排队抱怨 | 验证器仅匹配少数“玩家抱怨”表达，未约束玩家任务证据类型 | 玩家任务的事实/推断必须引用评论；玩家推断所有引用均须是带原始身份的真实评论；拒绝该草稿并保留失败核验 |
| 重复查询 | 只有总预算，没有规范化参数调用账本 | 规范化包含默认值的参数，阻止重复成功/空结果/不可重试失败；仅超时允许再执行一次 |
| 输出结构错误 | 真实模型可能漏字段、返回多个 JSON 或错误动作 | 保留严格 JSON/Pydantic 拒绝，不做静默修复；增加 ID 格式及查询统计结构校验，记录错误调用 |
| 聚合统计引用单篇新闻 | 工具返回统计值与样本 URL，没有查询级证据身份 | 增加 `query_id`、完整范围、原始记录身份和哈希；统计与新闻 claim 分开，并重新查询基础记录校验 |

## 2. 意图与工具契约

| 主意图 | 规则计划工具（最后均强制核验） | 额外范围 |
| --- | --- | --- |
| news_query | search_game_news → verify_evidence | 禁止自动扩展为热点/趋势/玩家分析 |
| hotspots | search_game_news → get_hotspots → verify_evidence | 资讯为空跳过热点；保留先查询原文的既有行为 |
| trends | analyze_trends → verify_evidence | 不额外查询热点或评论，不称为玩家热度 |
| evidence_verification | search_game_news → verify_evidence | 按任务范围建立证据账本后优先核验，不做综合分析 |
| player_insights | get_player_insights → verify_evidence | search_game_news 仅为可选背景工具，其结果不能支持玩家结论 |
| version_update / game_event | search_game_news → get_hotspots → verify_evidence | 保留主题过滤 |
| growth | search_game_news → get_hotspots → get_player_insights → verify_evidence | 创意是待验证假设；不宣称需求或效果已成立 |
| comprehensive | 五工具组合 | 只有明确综合目标才自动执行完整组合 |

`TaskPlan`公开 `intent`、`planned_tools`、`optional_tools`、`forbidden_tools`。引擎拒绝超范围工具，模型不能任意增加任务目标。语句中的游戏/时间仍经过明确作用域解析；缺失/多游戏/不支持时间返回 needs_input。识别仍是可解释规则，尚未增加在线语义路由请求；复杂表达的泛化能力需要下一轮真实 LLM 验收，不能用本固定集成绩证明。

## 3. 运行模式与兼容性

规范运行模式是 `AgentResult.run_mode = rule / mock / real_llm`。规划、决策、LLM、工具、报告阶段分别记录在 `execution_metadata`，每次模型调用有 `LLMCallState.execution_mode`，每次工具尝试有 `ToolCallRecord.execution_mode`。

例如本轮 Mock 实验：规划 `rule`、决策/LLM/报告 `mock`、工具 `sqlite`。这代表脚本模型与真实临时 SQLite 工具混合执行，**不是真实模型调用**。调用方注入 Mock 时必须显式传 `execution_mode="mock"`；Mock 工具需显式传 `tool_mode="mock_tool"`。模式不通过报告文字、模型名或 API Key 猜测。

原 `mode=rules/llm` 字段仅保留作旧调用方兼容标记，既有测试断言未删除；它不能区分 Mock 与真实模型，界面和新审计均使用规范 `run_mode` 与各阶段元数据。报告标题/局限由应用生成，模型不能通过自由文本绕过引文要求。模型自身的未引用推论不会因为出现在标题或局限中而发布。

## 4. 玩家证据边界

真实评论读取始终使用 `data_scope=real`、`source_type=community`，模拟评论不会补位。每个评论证据保留 `source_name:external_id` 身份，工具返回 `comment_id`，claim 通过 `evidence_id`关联该证据；ID/URL/内容再次回查 SQLite。

无真实评论的玩家任务在规则路径返回 insufficient_data 和空 claim。LLM 若提交用新闻支持的玩家事实或推断，验证器拒绝整份不合格报告，不会把坏结论静默删掉再伪装成功。T39实际结束状态是 limit_reached、report=null，核验记录中保留 `no_real_player_feedback`，这是安全拒绝故障的验收通过，**不是完成了玩家洞察**。探索创意只能标记 `operational_hypothesis`、以“假设：”开头且效果待验证。

## 5. 重复调用与终止

- 查询签名包含工具名及经过 Pydantic 规范化的全部参数；省略默认参数与显式传默认值视作同一查询。
- 同轮无新证据时不再执行相同查询；返回可见 duplicate_call。被阻止的尝试仍保留在轨迹并计入调用预算，没有通过隐去尝试美化工具 precision。
- 只有工具 TimeoutError 可重试一次；数据库/返回结构/参数错误不做无限自动重试。LLM 传输重试仍由现有 SDK 配置管理，没有叠加新重试层。
- 决策最多8次；查询最多 `max_tool_calls-1` 次，最后一次预算保留给强制证据核验。预算耗尽时不发布未经核验报告。
- 证据核验允许修改草稿后重试；它必须回查数据库，不能简单缓存为永久有效，数据库变化会使原证据失效。

## 6. 统计证据

`IntelligenceReport.statistics`与新闻/推断/假设 claims 分离。每项统计只接受 `query_id`、固定 metric（publication_count/sample_count）和严格整数 value，不能借用新闻 URL 作为统计出处。

工具 provenance 包括游戏、查询参数、起止时间、real 范围、500条读取上限、截断标记、每条基础记录的来源/原始身份/URL/内容哈希以及实际计数。核验时依据同一条件重新查询并比对整个快照；伪造 query_id、错误数值、记录被改动均无法通过。统计只描述库内已采集资料；截断时不宣称完整覆盖。资讯发布数仍不等于玩家讨论量。界面展示查询级统计ID，并可在原有工具结果展开查看基础记录。

自动评分原有 claim 指标不包含新增 statistics，不混用两种分母。查询级统计正确性由新增回归测试单独验证，不能声称已有40条集完整覆盖了新统计结构。

## 7. 修改文件

- `agents/intelligence_agent.py`：主意图、必要/可选/禁止工具、发布模式、作用域与预算控制。
- `agents/intelligence_models.py`：意图、原始身份、统计和模式元数据契约。
- `tools/registry.py`：规范化调用账本、超时有限重试、超范围工具拒绝。
- `tools/game_tools.py`：评论身份、查询 provenance、玩家/统计核验。
- `utils/llm_client.py`：通过 ContextVar 传递显式模型执行模式；决策结束后在 finally 恢复。
- `ui_pages/agent.py`：读取规范模式，展示查询统计。
- `tests/test_agent_optimization.py`：19项新增回归。
- `tests/agent_evaluation/run.py`：显式 Mock/真实/规则模式、评测源码指纹。
- `tests/agent_evaluation/scoring.py`：仅补充三种新增 Goal 的名称映射，不改阈值、gold 或证据判据。
- `tests/agent_evaluation/compare.py`：重评旧轨迹、验证原分不变，输出全部40个ID的逐项前后对照。
- 两份交付报告及 [本轮完整证据目录](test-evidence/agent-optimization-2026-12-07/)。

## 8. 实际结果

| 模式 | 样本 | 意图准确率：前→后 | 工具 P/R/F1：前→后 | 完成率：前→后 | 数据边界：前→后 |
| --- | ---: | --- | --- | --- | --- |
| 规则 | 32适用任务 | 65.63%→100% | 62.39/100/76.84%→94.44/100/97.14% | 62.50%→100% | 96.88%→100% |
| 脚本化 Mock | 40 | 55.00%→100% | 61.48/100/76.14%→90.36/100/94.94% | 27.50%→100% | 27.50%→100% |

规则原文支持率为111/123=90.24%→79/88=89.77%，未自动判定9条运营假设仍需人工复核。Mock为45/55=81.82%→45/54=83.33%，1条无依据推断被拒绝，另9条假设待复核。不能把100%自动任务通过率改写成所有语义结论均已被证据证明。

规则工具平均3.41→2.25次；Mock响应平均3.18→2.20次、工具3.05→2.075次。规则仍多出4次原文查询；Mock多出8次额外/重复尝试，均被独立评分计为FP，所以工具 precision不是100%。Token为null（没有真实API usage），没有编造成本。

固定数据集版本仍为 `agent-eval-v1.0.0`，SHA-256为 `37b22cfafd9d713e7f97a8d9ba3e04ab26f3f54ab7b50a23da454e3a90938287`。规则32条分母与原实验一致；T33–T40依赖LLM错误注入，在规则模式标为不适用，未伪装成通过。Mock执行全部40条。比较器用当前评分器逐条重评旧72条结果，验证**所有原评分字段完全一致**；没有为了新输出修改人工预期。

逐任务变化、精确分子分母、耗时与可重复命令见 [前后评测对照](AGENT_EVALUATION_COMPARISON.md)。

## 9. 新增测试与完整回归

新增19项：5种交付目标路由、显式Mock与混合阶段模式、规则无LLM、无评论且有新闻/模拟评论、T39拒绝发布、评论原始身份、参数默认值去重、超时最多重试一次、禁止扩展工具、3种结构异常、统计快照变化、单篇新闻不能证明统计、伪造查询ID。

完整执行：`.venv/bin/python -B -m pytest -q -p no:cacheprovider --tb=short`，**694 passed in 9.11s**（原675项加19项）。旧测试及断言未删除/放宽。固定集实验独立于pytest，不把694项单元/集成测试称为694条Agent能力任务。两个最终manifest均确认实验期间业务源码未变化。生产SQLite SHA-256仍与此前真实验收记录一致。

## 10. 尚未解决的问题与在线验收条件

1. 真实 LLM 的漏字段、多JSON对象和动态决策质量尚未在线复验。本轮保持严格拒绝，不承诺模型不会产生非法输出。
2. 规则意图仍有语言覆盖局限；组合表达、否定、跨语言与新任务可能误判。本轮未上线新的模型意图裁判。
3. 玩家/统计用语的辅助检查仍含启发规则，可能过度拒绝或漏掉隐晦语义；机械溯源不等于完整语义蕴含验证。
4. 查询级证据目前只支持两种明确指标，读取上限500，非全网统计。大工具结果仍受80,000字符上下文上限约束，超限会失败而不是补造结果。
5. 脚本化Mock跟随实际计划执行固定协议，不衡量真实语言理解；本次优化使用过同一40条样本，存在对固定集适配风险，需要新的人工保留集。
6. 旧四条真实LLM记录保持原有失败结论，没有用新Mock成绩替换，也未把它们事后改写为新代码在线成功。

**具备进入小批量、受控真实LLM在线验收的工程条件，尚不具备宣布真实Agent全面可靠的依据。** 建议保持原模型配置，先逐条执行A–D，沿用每任务最多8次决策/现有工具预算，核对新的运行模式、结构失败记录、评论不足边界和query_id统计溯源，再决定是否扩大样本。
