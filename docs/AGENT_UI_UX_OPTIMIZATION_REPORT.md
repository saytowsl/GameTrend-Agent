# Agent 对话工作区 UI/UX 优化报告

日期：2026-12-07（Asia/Shanghai）。本轮只调整展示、只读展示适配和测试；没有修改 Agent 决策、工具处理器、Pydantic 业务结构、数据库 Schema 或私有模型配置。

## 1. 交付结果

工作区保留深色背景、荧光绿色 GameTrend 品牌和原十页导航，采用“任务 → 状态 → 轨迹 → 证据 → 报告 → 下一项任务”的布局。当前服务已启动：

**[打开 Agent 工作区](http://127.0.0.1:8510/?page=agent)**

启动命令：

```bash
.venv/bin/python -B -m streamlit run app.py --server.port 8510 --server.headless true --server.fileWatcherType none
```

原8501服务保留，8502已有进程占用，因此本轮采用8510。新浏览器会话从空工作区开始；截图中的报告由实际提交任务后获得，并非静态填充。

## 2. 修改文件

| 文件 | 内容 |
| --- | --- |
| `ui_pages/agent.py` | 工作区布局、快捷任务、任务输入、状态卡、轨迹、证据卡、分区报告和脱敏展示 |
| `ui_pages/agent_viewmodel.py` | 从现有 AgentResult 只读派生展示状态、计数、耗时、核验状态与空状态原因 |
| `ui_pages/agent_style.py` | 工作区专属颜色、卡片、响应式网格、换行和间距，无动画 |
| `app.py` | 仅在Agent页隐藏重复的产品大标题，保留原导航及页面标题；其他页面路径不变 |
| `tests/test_agent_workspace_ui.py` | 25项展示、交互、数据边界、安全与空值回归 |
| `scripts/check_agent_workspace_ui.cjs` | 本机Edge实际页面检查、真实Rule任务、其他页面检查和截图 |
| `README.md`、`docs/TEST_REPORT.md` | 新工作区入口、验证结果和限制 |
| 本报告及 `docs/test-evidence/agent-ui-2026-12-07/` | 截图、浏览器检查与完整pytest XML |

既有 `agents/`、`tools/`、采集模块、热点评分、模型服务与数据库模型保持不动。业务源代码指纹与上一轮优化记录一致，详见本轮 `verification.json`。

## 3. 前端体验

- 五个快捷任务真实填入输入框，不立即提交、不自动消耗模型额度。跨游戏比较入口保留原查询，后端如实要求拆分，不伪装成已支持跨游戏分析。
- 游戏、24h/7d/30d窗口和分析目标可组成可编辑的自然语言任务。手写任务原样传给Agent，选择框不会暗中覆盖自然语言中的作用域。
- 调用设置收进弹出面板。Rule默认执行；打开LLM开关并提交后才使用现有模型配置。历史保留最近四次，旧任务默认折叠，清空功能保留。
- 指标卡展示实际请求数、工具尝试数、证据数和运行模式；总耗时后端未提供，因此显示“未提供”。不把工具时间之和冒充任务总耗时。
- 五步状态卡展示规划、决策、工具、核验、报告的实际结果。摘要可悬停查看全文；展开“Agent任务规划”可查看全部原因和结果。
- 工具轨迹按已提供时间排序，展示真实参数、摘要、耗时、状态、错误码、相关证据及完整输入/输出。重复调用、超时和参数错误分别标记。
- 证据中心默认折叠。有记录时展示来源、日期、原文、URL、ID、原始记录身份、对应结论和核验状态；无记录时显示明确空状态及实际工具/任务原因。
- 报告按A核心摘要、B原始事实、C热点与趋势、D模型推断、E运营假设分区。首屏只预览前两条引文，其他原文可展开完整查看，不修改原始claim。
- 趋势仅使用成功 `analyze_trends` 返回的series绘图；缺少该结果不补绘，始终说明资讯发布数不是玩家热度。热点是实际工具候选，保留证据ID。
- 工作区CSS独立命名，长标题、正文可换行，代码和表格自身横向滚动；底部输入框在文档流中，不悬浮遮挡报告。

## 4. 后端数据依赖与缺失值

| 展示内容 | 实际字段 | 兼容处理 |
| --- | --- | --- |
| 总体状态 | `AgentResult.status` | 不将partial或insufficient_data改为success |
| 运行模式 | `run_mode` | 显示Rule / Mock / Real LLM；不读报告文字猜模式 |
| 工具真实性 | `execution_metadata.tool_mode`、`calls[].execution_mode` | mock_tool醒目标记；该输入不发布为原始事实 |
| 游戏、窗口、目标 | `plan.game_name/window/goals/as_of` | 无plan显示未提供及实际错误 |
| LLM请求数 | `llm_calls[].attempted` | 仅计attempted=True的SDK决策操作；未知字段显示未提供；不估算SDK内部HTTP重试次数 |
| 工具次数 | `len(calls)` | 包括被拒绝、失败和重复尝试；不声称均执行成功 |
| 工具耗时 | `calls[].started_at/finished_at` | 使用真实时间差；缺失不填0 |
| 决策耗时 | `llm_calls[].duration_ms` | 已提供记录合计，缺失显示未提供 |
| 总执行耗时 | 当前没有对应字段 | 明确显示未提供，未修改业务契约补造时间 |
| 证据 | `evidence[]`、`record_ref`、`is_mock` | 不创建任何新证据或来源URL |
| 核验 | `verify_evidence`最后一次结果及其arguments | 有效不等于每条检索记录都已引用；失败证据不能进入事实区 |
| 事实/推断/假设 | `report.claims[].kind/text/citations` | 展示前再检查ID/URL匹配；事实还需逐字对应原文；不符合条件的内容隐藏并提示 |
| 统计来源 | 工具`provenance.query_id`和实际series | 不把查询统计随意归给单篇新闻 |
| 置信度 | 当前Agent report没有该字段 | 显示未提供，不以默认高分或0代替 |
| 完整创意要素 | 当前report仅有hypothesis文本与引用 | 独立名称、目标人群、用户问题、结构化步骤、指标和风险清单均标未提供；不从通用模板填造 |

本轮没有把其他增长创意模块的数据偷偷拼进本次Agent报告。若要完整展示创意结构或任务总计时，需要后续明确扩展后端契约，不能由本轮UI捏造。

## 5. 状态展示规则

| 后端/实际情况 | 展示状态 | 说明 |
| --- | --- | --- |
| success | success · 已完成，绿色 | 只对应实际完成状态 |
| partial | partial_success · 部分完成，琥珀色 | 保留目标/证据不足提示 |
| insufficient_data | insufficient_data · 数据不足，琥珀色 | 不显示完整成功 |
| error | failed · 执行失败，红色 | 使用真实错误，隐藏敏感内容 |
| limit_reached | failed · 调用预算已用尽 | 无通过核验报告时不发布草稿 |
| needs_input | pending · 待补充任务 | 显示实际游戏/时间等澄清要求 |
| 未执行阶段 | pending · 待执行 | Rule的LLM阶段明确写未启用 |
| 后端调用尚未返回 | running · 任务执行中 | 只展示真实正在等待调用；不模拟各子阶段进度 |
| cancelled | cancelled · 已取消，灰色映射 | 当前后端没有取消接口，未提供虚假的取消按钮或声称验证实际取消 |

阶段状态与任务总体状态独立。例如数据为空时“规划完成”和“零结论核验完成”可以为绿色，但“工具数据不足”和“报告数据不足”仍为琥珀色，总任务绝不显示成功。

证据标记严格区分：已检索未引用、引用核验通过、核验未通过、Mock工具测试输入。最后一次引用核验通过不等于独立事实核查，更不证明推断或运营效果成立。Mock模型与真实SQLite混合执行时保留两者实际模式；Mock工具输入不会发布为真实原文事实。

## 6. 测试与实际验收

完整命令：

```bash
.venv/bin/python -B -m pytest -q -p no:cacheprovider --tb=short --junitxml=/tmp/gametrend-agent-ui-regression.xml
```

**719 passed in 9.94s**，原694项保留，新增25项，旧断言未删除或放宽。

新增覆盖：9种状态映射；Rule/Mock/Real LLM三种元数据展示；无证据、预算导致的部分成功、工具失败和超时；重复调用；失败核验；不一致报告的事实拦截；Mock工具原始事实保护；长标题/长报告/HTML及凭据脱敏；快捷任务真实填入且不执行；结构化任务实际调用临时SQLite工具；真实趋势结构；缺少请求审计字段的空值显示。

三种模式的展示测试使用离线SDK注入与临时SQLite，其中Real LLM标签用例只是显式元数据展示验证，**不是在线真实LLM验收**。测试夹具没有写入业务数据库。浏览器任务只采用Rule；未发起新在线模型测试。

本机Edge真实页面检查覆盖1440×1000和1280×800：

1. 实际填入快捷任务，确认填入时不执行。
2. CS2最近30天热点及三条运营建议：实际执行查询、热点、评论、证据核验，返回6条来源证据；无真实评论，因此总体保持部分完成。
3. CS2最近7天真实玩家反馈：实际评论样本为0，显示数据不足和空证据说明。
4. CS2最近30天新闻：实际读取SQLite并核验来源，检查完整成功展示。
5. 另外九页逐页访问，无Streamlit异常与JavaScript未处理错误；没有点击采集/模型生成按钮。
6. 1440px和1280px任务页面均无文档级横向溢出。SQLite文件前后SHA-256一致。

浏览器控制工具因本机辅助程序缺失无法启动，本轮改用本机Edge无界面浏览器。首轮脚本曾因新标题的精确文字定位不匹配而超时；失败记录保留在证据目录根部，定位修正后的最终记录位于 `release/browser-checks.json`，没有将失败改写为成功。

## 7. 实际页面截图与证据

以下是实际Streamlit、实际SQLite和Rule任务的截图，不是设计稿：

![工作区与任务输入](test-evidence/agent-ui-2026-12-07/release/01-workspace-1440.png)

![实际任务执行状态](test-evidence/agent-ui-2026-12-07/release/02-execution-1440.png)

更多检查：

- [证据中心](test-evidence/agent-ui-2026-12-07/release/03-evidence-1440.png)
- [结构化报告](test-evidence/agent-ui-2026-12-07/release/04-report-1440.png)
- [1280px笔记本布局](test-evidence/agent-ui-2026-12-07/release/05-execution-1280.png)
- [数据不足状态](test-evidence/agent-ui-2026-12-07/release/06-insufficient-data-1280.png)
- [工具执行时间线](test-evidence/agent-ui-2026-12-07/release/07-tool-timeline-1440.png)
- [空证据原因](test-evidence/agent-ui-2026-12-07/release/08-empty-evidence-1280.png)
- [新闻查询成功状态](test-evidence/agent-ui-2026-12-07/release/09-success-1280.png)
- [最终浏览器检查](test-evidence/agent-ui-2026-12-07/release/browser-checks.json)
- [完整回归XML](test-evidence/agent-ui-2026-12-07/pytest.xml)
- [数据及源码完整性](test-evidence/agent-ui-2026-12-07/verification.json)

## 8. 当前边界

- 没有后端流式事件或取消接口，因此没有模拟逐步进度，也没有可取消正在运行任务的按钮。
- 总计时、推断置信度和完整创意字段未提供，页面诚实保留空值。现有业务输出未被修改。
- 追问仍是原有独立任务，需要游戏和时间范围，不假装具备跨任务记忆；跨游戏比较仍要求拆分。
- 语义支持度取决于后端证据检查与人工复核；UI额外校验只能防止明显的未引用事实，不证明模型推断正确。
- 实际浏览器未开启真实模型付费调用。认证、网络、模型质量问题仍属于后续在线验收范围。
- 当前验证为本机Edge和指定桌面尺寸，不声称已完成所有浏览器、屏幕阅读器或移动端验收。
