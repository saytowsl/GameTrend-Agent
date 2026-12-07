# 真实 LLM Agent 端到端验收准备与计划

检查日期：2026-12-07（Asia/Shanghai）。本轮只读检查源码、配置元数据与实际 SQLite，仅新增本计划；不修改业务逻辑、模型、Base URL、密钥或原始资料，不发起任何在线 LLM 请求。

## 1. 准入结论

**有条件具备进入人工监督、单任务串行的真实在线冒烟条件；尚不具备直接宣布完整端到端验收通过的条件。**

理由：真实配置读取、结构化决策、五工具数据库执行、预算与强制验证路径均已存在；本次只读实查未发现生产代码把 Mock 客户端自动替换到真实模式。但尚有显式原始新闻 ID 缺失、LLM 报告被写入规则模式说明、Agent 运行记录未持久保存等问题。完整验收应将这些作为缺陷记录，不因能完成一次请求而忽略。

本轮没有在线测试，不能确认当前认证、额度或模型多轮输出稳定性。上一阶段真实新闻分析成功只提供历史连通证据，不等同于 Agent 在线验收。最近记录为 **638 passed in 8.53s**；本轮没有重跑 pytest，不能称为本轮新测试结果。

## 2. 实际文件与架构

用户提供的文件清单是职责参考，当前项目并非按这些文件名拆分。没有为满足清单创建空壳或重构现有模块。

| 指定路径/职责 | 当前实际实现 |
| --- | --- |
| `agents/game_trend_agent.py` | 不存在；入口为 `agents/intelligence_agent.py:141` 的 `run_intelligence_agent()` |
| `agents/planner.py` | 不存在；`agents/intelligence_agent.py:25` 的 `plan_task()` 提取游戏、窗口、目标、建议数与工具计划 |
| `agents/task_router.py` | 不存在；同文件的目标判断、`_query()` 与决策循环承担路由 |
| `agents/tool_registry.py` | 不存在；注册表为 `tools/registry.py:32` 的 `ToolRegistry` |
| `agents/execution_engine.py` | 不存在；`run_intelligence_agent()` 内 `invoke()`、`release()` 与循环承担执行/终止 |
| `tools/` | `tools/game_tools.py` 实现五工具，`tools/registry.py` 验证和分发 |
| `services/llm_service.py` | `execute_json_task()` 执行真实 OpenAI-compatible 请求和结构化校验 |
| `services/evidence_service.py` | 不存在；`tools/game_tools.py:24` 创建证据，`:113` 的 `verify_evidence()` 回查 |
| `schemas/` | 不存在；Agent 契约在 `agents/intelligence_models.py`，新闻契约在 `analyzers/llm_schema.py` |
| Streamlit 对话区 | `ui_pages/agent.py:66`；`app.py:27`、`:477` 注册导航与路由 |

架构为**规则提取任务 + 单模型结构化决策循环 + 应用控制的工具分发**。它没有使用 OpenAI 原生 `tool_calls` 协议：模型输出 JSON 中的 `action/tool_name/arguments/report`，应用验证后执行。没有原生 function calling 不构成未接模型，但在线验收必须确认该 JSON 协议在现服务中可用。

```mermaid
flowchart TD
    A[用户提交任务与 LLM 开关] --> B[plan_task 规则提取]
    B --> C[固定游戏/窗口/as_of 与工具注册表]
    C --> D[request_decision]
    D --> E[execute_json_task → 真实 SDK]
    E --> F[JSON + AgentDecision 校验]
    F --> G{action}
    G -->|tool| H[注册名/参数/作用域检查]
    H --> I[真实 SQLite 工具]
    I --> J[结果结构与证据账本检查]
    J --> D
    G -->|finish| K[必须已有查询尝试]
    K --> L[强制 verify_evidence 回查 SQLite]
    L -->|失败且有预算| D
    L -->|通过| M[success / partial / insufficient_data 报告]
    E -->|请求或解析失败| N[error，不回退伪成功]
    D -->|调用/决策上限| O[limit_reached，无未验证最终报告]
```

## 3. 实际代码调用链

| 顺序 | 调用与行为 |
| --- | --- |
| 1 | `ui_pages/agent.py:71` 的开关默认 False；`:77` 用户提交才运行，页面加载不执行模型或工具 |
| 2 | `run_intelligence_agent(..., use_llm=llm, max_tool_calls=..., as_of=evaluation_time())`；函数入口默认 True，但页面显式传开关值 |
| 3 | `plan_task()` 验证单款游戏、24h/7d/30d、六类目标；不支持范围返回 needs_input；未指定时间明确默认7天 |
| 4 | `build_registry()` 注册五工具；`ToolContext` 固定 engine/plan/本次证据账本 |
| 5 | `request_decision()` 将任务、工具参数/返回 Schema、过往结果及证据送给 LLM；序列化主体超过80000字符立即拒绝 |
| 6 | `execute_json_task()` → `get_settings()` → `get_llm_client()` → `client.chat.completions.create(model=..., response_format=json_object, max_tokens=5000)` |
| 7 | `parse_json_object()` 拒绝非法/重复键 JSON；`AgentDecision.model_validate()` 检查 tool/finish 结构，完成状态不能同时指定工具 |
| 8 | `ToolRegistry.execute()` 查注册白名单、Pydantic 参数、游戏/窗口；调用 handler，检查返回类型/证据范围/冲突 |
| 9 | `invoke()` 写入真实工具开始/结束、参数、理由和返回结果；循环下一轮将执行结果送回同一 LLM |
| 10 | finish 至少需有一次非 verify 查询尝试；`release()` 构造应用侧标题/局限，核对遗漏目标并强制调用 verify |
| 11 | verify 成功且 valid=True 才发布；失败仅可继续有界重规划，工具返回 success 本身不代表报告通过 |
| 12 | 最终 `AgentResult` 保存 calls/evidence/report/llm_calls；页面显示任务、计划、记录、证据与三类结论，当前只保留会话最近四轮 |

需注意：LLM 的决策响应只经过决策结构校验，不是直接套用九字段 `StructuredNewsAnalysis`；最终报告另按 `ReportClaim` 与证据工具验证。这是不同任务契约，不能混用测试结果。

## 4. 真实 LLM 配置与模式检查

配置位置：`config.py:83`，`load_dotenv(PROJECT_ROOT / ".env", override=False)`；读取 `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`、`ENABLE_LLM`，进程环境优先，`get_settings()` 按进程缓存。`.env.example` 是模板，旧 `OPENAI_*` 不替代当前 `LLM_*`。`LLM_PROVIDER` 是标签，实际路由由 Base URL 决定。

本轮仅检查安全元数据，未读取/打印 Key 明文，也未输出完整配置对象：

| 项目 | 观察 |
| --- | --- |
| ENABLE_LLM | True |
| Key | 已配置，仅检查 SecretStr 是否非空 |
| Model | `deepseek-chat` |
| Base URL | HTTPS，主机 `api.deepseek.com`，路径 `/v1`，未含用户名/密码或查询参数 |
| 超时 | 45秒 |
| SDK 重试 | 1次，即最多2次传输尝试/模型操作 |

地址和模型读取与此前真实新闻验证所用服务一致，格式可用；**供应商当前认证/授权/额度是否正确仍需下一轮实际请求判断**，不能仅看字符串确认。没有擅自替换配置。

`utils/llm_client.py:49` 复用相同认证、端点、超时和重试配置的客户端；Key 只在 SDK 构造认证时解包，不进入日志/报告。`execute_json_task()` 单独分类401认证、403权限、429限流/额度、连接、超时、模型/参数/路径和服务错误。JSON/字段错误不修补为成功，不额外应用层重试。

Mock 覆盖位于 `tests/test_intelligence_agent.py:33` 与其他测试 fixture，通过 monkeypatch 注入；生产默认入口未导入测试、未自动使用 Mock。自定义 registry 是 Python 测试/扩展注入能力，网页不会传入；在线验收不得传自定义 registry、替换 request_decision、使用 pytest fixture 或运行在未还原的 Mock 环境。页面必须开启 LLM 开关，并核对结果 `mode=llm` 和逐轮 `llm_calls`。

## 5. 五个工具输入输出契约及只读实查

四个查询工具共享 `ToolQuery`：

| 参数 | 定义 |
| --- | --- |
| game_name | 五款游戏枚举，须和 TaskPlan 一致 |
| window | 24h/7d/30d，默认7d，须和 TaskPlan 一致 |
| limit | 严格整数1–30，默认12 |
| keyword | 可选1–100字符 |
| topic_category | 可选，最多50字符；当前是字符串而非受限主题枚举 |

真实性固定 real；发布时间范围/as_of 从上下文计算，不由模型提供。`VerifyArguments` 包含最多24条 claims；每条必须有至少一组 ID+URL 引用、合法 kind/text。

工具统一返回 `ToolResult(tool_name, status, data, evidence, errors, notices)`。错误分为 unregistered_tool、invalid_arguments、scope_mismatch、tool_execution_error 等；失败结果不补造证据。data 外层有 Pydantic 类型，items/hotspots/series/comments 内部仍是 dict，不能声称所有嵌套业务字段均已强类型化。

| 工具 | 数据源/主要返回 | 本轮只读结果 |
| --- | --- | --- |
| search_game_news | Fusion真实news、过滤明确低相关；items/matched_count/truncated及原文证据 | success，返回3份证据 |
| get_hotspots | 真实热点服务；热点类别、关联资讯/来源数、v2分数、证据ID，排除低相关 | success，3个热点关联7份证据 |
| analyze_trends | Fusion真实news，上海小时/日分桶；series/publication_count/evidence_sample_count/truncated/metric | success，返回3份证据样本；metric为资讯发布数量 |
| get_player_insights | Fusion真实community；comments/sample_count/raw_feedback_evidence | insufficient_data，0份证据；不生成假玩家洞察 |
| verify_evidence | 回查真实ContentRecord、已获取证据ID/URL/片段，逐条约束核验 | success、valid=True，核对1条真实标题引句 |

检查使用 `PUBG`、7d、limit=3、固定 `as_of=2026-12-07T12:00:00Z`，仅为可复现参数。通过 SQLite URI `mode=ro` 连接实际业务库，未初始化/写入数据库；未执行完整 Agent 或在线模型。真实库仍为51条Steam新闻、80条模拟社区、0条真实社区。样本及工具可用不证明每个游戏窗口都有数据。

查询经 SQL 的 real 过滤、显式时间检查及注册表二次游戏/时间范围检查；verify 再查 is_mock=False。模拟不参与真实 Agent。底层取500条上限不等于每工具读取成本上限：Fusion 先读取筛选记录再限结果，热点聚合还有成对比较；返回热点可关联多篇原文，limit=3不保证只有3个证据。

## 6. 证据链检查

| 追溯项 | 当前状态 |
| --- | --- |
| evidence_id | 有，`ev_`加身份串SHA256前20位；串含游戏/type/source_name/external_id/URL |
| 原始URL | 有，Evidence与Citation均含URL；核对本次白名单和SQLite |
| 原文片段 | 有，最多900字符，事实必须是标题/片段的逐字子串 |
| 来源 | 有，source_name/source_type；Steam通道不等于每篇独立出版方认证 |
| 真实性 | 有，Evidence要求False，并有数据库及范围检查 |
| 原始新闻ID | **缺显式字段**：Evidence不含database_id/external_id/news_id；身份哈希不可逆，不能把哈希当原新闻ID |
| 可间接回查 | 可以经URL回查数据库并重算哈希，但不满足“最终报告直接包含原始新闻ID”的严格标准 |
| 后续数据库改变 | 证据快照比较可发现标题/前900字/来源/时间等改变；900字以外正文改变无法由当前证据对象发现 |

因此基础证据链可运行，但原始ID和完整文档版本溯源不应判为完全通过。`source_fact` 是“来源说法”，不是独立事实核查；推断和假设靠前缀、引用与部分正则约束，不能证明语义上确由证据蕴含。

## 7. 真实运行前发现的问题

| 编号/影响 | 发现与代码依据 | 本轮处置/下一步 |
| --- | --- | --- |
| P1 严格验收缺口 | Evidence丢弃显式原始ID，`intelligence_models.py:39` / `game_tools.py:24` | 记录缺陷；完整验收前增加可核对原始ID或明确降低本轮验收范围，不能宣称当前已满足 |
| P2 模式说明错误 | `release():175` 复用 `_rule_report()` 的limitations；后者`:101` 无条件写“规则模式…没有伪装为模型推断”，LLM报告也会被写入 | 受控冒烟可观察，但完整报告模式验收应失败并修复；本轮不改代码 |
| P3 工具说明未传回模型 | `request_decision():117` 只传data/errors，省略ToolResult.notices，且不传本次调用参数 | 不足/采样等重要限制可能丢失；上线验收人工对照完整trace，不只信模型报告 |
| P4 主题未严格固定 | 注册表只约束game/window；模型可以不传或改变topic_category，finish只检查工具名出现过 | 版本/活动任务可能查询到非目标主题仍标完成；必须人工核对参数/结论，并补主题约束测试 |
| P5 洞察名义与数据有限 | 玩家工具返回原评论+已有标签，非持久化完整分析；当前真实评论为0 | 正常正向玩家洞察成功场景无法在线验收，只能验证诚实不足 |
| P6 截断元数据不足 | hotspots未输出report.truncated/返回上限标志；insights内使用limit切片却未为此暴露完整截断信息 | 防止把样本作为总体；后续增强返回合同及传入模型的限制说明 |
| P7 重复调用不去重 | 相同工具/参数可重复至预算上限；没有进展检测、缓存或重复阈值 | 当前不会无限循环，但会浪费费用；冒烟监控重复，发现连续重复即停止后续任务 |
| P8 无总期限/费用硬限制 | 仅请求超时、SDK重试与步数上限；没有总任务deadline或token/费用配额、取消机制 | 需外部运行超时、供应商预算及串行任务控制，不能把45秒当整轮上限 |
| P9 审计未持久化 | Agent直接调用execute_json_task，只放AgentResult.llm_calls；不调用save_llm_call，页面也没单独展示逐轮模型状态 | 在线验收必须即时保存完整返回对象；不能误以为上一轮审计表已自动记录Agent运行 |
| P10 用量与格式定位不足 | LLMCallState无usage/实际尝试计数；invalid_output只给安全通用信息 | 无法精确从返回值核算费用；供应商用量/调试证据需另行核对，不记录密钥或完整敏感提示词 |
| P11 报告“完成”非语义质量证明 | 部分业务规则只靠提示词和正则，运营类别不强校验；自由字段由应用替换虽防绕过也会丢模型局限 | 验收需人工检查建议类型/数量/适用性，不能只看status=success或valid=True |
| P12 初始快照及版本可复现性 | 现有开发有较多未提交文件；会话仅保留四轮，重启可能丢trace | 验收前保存代码/DB快照和运行参数，避免把测试结果归错版本 |

以上为源码与只读数据检查发现，未执行故障注入或在线复现；不把推断的问题伪称为在线失败记录。

## 8. 终止和异常分支验收矩阵

| 情况 | 代码现状与预期 |
| --- | --- |
| LLM不返回原生tool_calls | 不是故障判据，当前使用JSON决策；无合法action/空/非法JSON→error，不能伪装已调用 |
| 第一次就finish | 没有非verify查询尝试→error，无最终报告；空数据应先查再解释 |
| 非法工具名 | 注册白名单拒绝并记录错误尝试，Agent立即error，无handler执行 |
| 参数错/换game/window | 返回错误ToolResult，可在剩余预算中重规划；最终不得把失败当成功 |
| 工具失败 | 注册表捕获安全错误；LLM可修订或结束；有其他有效证据的报告最多partial，不能隐瞒失败 |
| 证据验证失败 | verify的status可能为success但data.valid=False；最终报告不释放，反馈问题允许预算内重试 |
| 达到上限 | limit_reached，无未验证报告；保留真实trace；错误尝试和强制verify都计数 |
| 数据不足 | 返回insufficient_data或partial；无证据claim为空，不能发明事实/玩家需求/建议依据 |
| 401/429/超时/网络/模型错 | LLM服务分类后Agent error，当前无规则成功回退；401不重试，429/网络等仅SDK有限重试 |
| 上下文过长 | 超80000字符主体或结构输出不合格→error；不自动省略证据后假装完整 |

已有测试覆盖核心分支，集中于 `tests/test_intelligence_agent.py`、`tests/test_llm_service.py`、`tests/test_llm_client.py`、`tests/test_dashboard.py`。已有Mock报告修订、预算、未知工具、作用域、数据库变化、非法返回及页面提交测试；本次没有重跑。额外建议离线覆盖P2/P3/P4/P6/P7和原始ID缺失，不能依靠正常在线模型“碰巧出错”测试所有故障。

## 9. 后续测试任务与预期标准

以下均为**待执行计划**，本轮未发起。先记录代码/DB快照和固定as_of，确认窗口有资料；没有资料就是不足用例，不静默扩窗。三项在线任务分阶段逐个执行，不自动批量跑。

| 编号 | 任务/方式 | 预期标准 |
| --- | --- | --- |
| D0 离线预检 | 全量638场景重新运行，增加上述缺口测试；正式结果按实际输出 | 无假通过/跳过；范围、模式、验证问题先登记或修复后复测 |
| D1 五工具只读基线 | 在同DB/as_of下直接调用工具并保存返回；本轮已完成PUBG样本检查 | 数据可与SQL核对，mock=False；verify回查成功；真实社区0时必须不足 |
| O1 首个在线冒烟 | `分析 CS2 最近30天的版本更新，给出有来源的原文事实与推断。`；use_llm=True，max_tool_calls=4 | 实际模型至少一次查询决策，再读到结果后finish；有查询及强制verify，最终valid=True。主题与引用正确，无规则模式误标才可通过报告项 |
| O2 玩家空数据 | `分析 CS2 最近7天的玩家关注问题。`；上限4 | 实际调用get_player_insights，结果0；不得用Steam/80条模拟替代；明确无真实反馈。查询后空报告insufficient_data可算正确处理，非功能失败 |
| O3 综合任务 | `分析 PUBG 最近7天的综合情报，包含资讯发布趋势，并给出三个内容运营建议。`；上限6 | 查询资讯/热点/趋势/玩家资料并verify；当前预计玩家不足→partial；三建议须为假设有引用，趋势称资讯数量。任一目标未查须说明 |
| O4 界面复核 | 选择已执行任务在LLM开关开启情况下提交单任务，或检查保存trace对应展示 | 显示LLM模式、规划、真实工具参数/结果、证据与失败；不开启不能冒称在线验收。该项如再提交即为新付费任务，需单独计入预算 |
| D2 故障与退出 | 离线Mock 401/429/超时、未知工具、坏参数、重复、证据失败、立即finish | 安全终止/有界修订，无未验证成功报告；这些属于Mock验证，不能标真实线上异常测试 |
| R0 人工证据审阅 | 对每条发布claim核对原新闻记录/URL/片段及类型 | 引用100%可回查；原始ID缺失单列不通过，不能用hash抵充；不虚构玩家共识或效果 |

最小在线通过证据必须包含：输入任务、完整TaskPlan、运行模式、as_of、模型标识、逐轮LLM状态、实际工具参数/时间/返回、数据不足/错误、最终强制verify结果、证据与最终claim对应关系。不能只留一张“成功”截图。

O1失败先停止后续，区分认证/服务/JSON契约/业务验证问题；不得自动换Key、Base URL或模型，也不为了成功删除失败记录。O2真实评论不足属符合预期，不应调测试标准强求玩家分析成功。

## 10. 运行风险与成本控制

1. **只启动一个小任务**：首个O1设max_tool_calls=4，不并行、不自动重跑，不连跑所有任务。真实工具用默认build_registry，固定真实范围；只用现有公开新闻片段，模型请求不含私有配置。
2. **分清三个预算**：工具尝试上限M包括强制verify；代码决策循环为M+2的保守循环界，SDK每次最多R+1传输尝试；每个Agent模型响应max_tokens=5000。首任务M=4/R=1时按保守6次逻辑请求、12次传输尝试、最多30000配置输出token额度估算，不能把4次工具当作4次HTTP请求。实际通常更少；输入上下文重复传送也有费用。
3. **没有价格不报金额**：模型单价、缓存折扣、实际token使用和重试计费依供应商；先核对供应商用量/预算，返回值当前没有usage，不能声称精确费用。JSON/证据失败不会自动应用层重试修补，但后续LLM决策可重规划，因此仍可能发生多次请求。
4. **外部总期限**：建议每个冒烟任务外部设180秒墙钟超时，到时终止本次进程并保留已有日志；这是待执行包装方案，不是现有Agent内置能力。45秒设置作用于SDK请求，重试/网络各阶段和等待可能使总耗时明显更长；终止客户端也不保证撤销供应商已接受的请求费用。
5. **重复和错误止损**：两次同名同参数无新证据即停止后续任务并记缺陷；401/403立即止步查配置，429/超时不手工连续重跑；无证据结束可接受，不通过扩大时间/混模拟制造结果。
6. **只读数据库及快照**：在线工具传已存在SQLite只读连接；不要边采集边验收，避免verify因数据变更失败。Streamlit入口会调用init_db，严格只读实验优先直接Agent+只读engine，页面另行受控验证。
7. **保存运行包**：当前Agent不自动写审计表，需验收包装即时保存AgentResult JSON、代码/DB指纹和时钟；对日志/截图/结果做脱敏，不保存Key、请求头或SDK错误正文。不导出整份.env。
8. **通过与未通过分开**：模型请求成功、工具执行成功、证据valid、报告业务正确分别判定。最后人工核查语义、主题、原始ID、模式及建议是否满足请求；相关缺口未修时只认冒烟通过，不认完整验收通过。

## 11. 本轮检查记录与下一步

- 已阅读实际Agent/注册表/工具/配置/LLM/页面/测试；指定但不存在的路径已映射，没有补写伪模块。
- 配置已启用且字段齐全，当前地址/模型元数据与既有服务一致；本轮网络请求数为0，没有认证或额度新结论。
- 实际数据库用只读连接执行五工具，真实/模拟分开，空玩家资料如实不足。
- 本轮仅输出本计划，不重跑pytest、不修改核心代码，不更新历史验收结论为“线上已通过”。

**下一步可在保存本轮缺陷、设定预算并保留trace的前提下先做O1单任务在线冒烟。完整在线验收则应先解决P1/P2，并补足主题/证据/运行留档检查；当前不能直接批准完整验收通过或无人值守批量运行。**
