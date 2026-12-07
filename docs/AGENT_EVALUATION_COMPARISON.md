# Agent 优化前后评测对照

日期：2026-12-07（Asia/Shanghai）。本轮只执行规则与脚本化Mock，没有新增真实LLM在线请求。

固定40条gold和SQLite fixture未修改。规则沿用32条适用样本；8条LLM故障注入在规则模式明确列为N/A，不计成通过。Mock执行40条。所有失败样本的原始输出继续保留。

评分器只为新增的三种Goal增加名称映射。比较程序重评了32条规则旧轨迹和40条Mock旧轨迹，并逐字段assert与保存的旧评分完全相同。没有修改预期工具、阈值、空数据政策或证据判据。

数据集版本：`agent-eval-v1.0.0`；SHA-256：`37b22cfafd9d713e7f97a8d9ba3e04ab26f3f54ab7b50a23da454e3a90938287`。

- [优化前完整记录](test-evidence/agent-evaluation-2026-12-07/)
- [优化后完整记录](test-evidence/agent-optimization-2026-12-07/)
- [机器可读逐项对照](test-evidence/agent-optimization-2026-12-07/comparison.json)
- [实现、根因和局限报告](AGENT_OPTIMIZATION_REPORT.md)

## 汇总结果

证据支持率仅包含可逐字核对的原文claim；推断/运营假设若无法自动证明则保留待复核。新增statistics以查询级契约单独核验，不加入旧claim分母。任务通过包括预期澄清、数据不足和安全拒绝，不能理解成每个任务都输出正常业务报告。

### 规则模式

| 指标 | 优化前 | 优化后 |
| --- | ---: | ---: |
| 样本数 | 32 | 32 |
| 意图准确率 | 65.63%（21/32） | 100.00% |
| 工具Precision | 62.39% | 94.44% |
| 工具Recall | 100.00% | 100.00% |
| 任务完成率 | 62.50% | 100.00% |
| 原文证据支持率 | 90.24% | 89.77% |
| 自动检出的无依据率 | 0.00% | 0.00% |
| 待人工复核率 | 9.76% | 10.23% |
| 数据边界遵循率 | 96.88% | 100.00% |
| 工具F1 | 76.84% | 97.14% |
| 任务失败率 | 37.50% | 0.00% |
| 平均模型/脚本响应数 | 0.000 | 0.000 |
| 平均工具尝试数 | 3.406 | 2.250 |
| 平均执行秒数 | 0.021995 | 0.020557 |
| 实际provider Token | null | null |

优化前失败ID：T10, T11, T17, T01, T02, T18, T03, T12, T04, T13, T25, T09。优化后失败ID：无。

事实claim计数：111/123 → 79/88；未判定：12 → 9。

### 脚本化 Mock 模式

| 指标 | 优化前 | 优化后 |
| --- | ---: | ---: |
| 样本数 | 40 | 40 |
| 意图准确率 | 55.00% | 100.00% |
| 工具Precision | 61.48% | 90.36% |
| 工具Recall | 100.00% | 100.00% |
| 任务完成率 | 27.50% | 100.00% |
| 原文证据支持率 | 81.82% | 83.33% |
| 自动检出的无依据率 | 1.82% | 0.00% |
| 待人工复核率 | 16.36% | 16.67% |
| 数据边界遵循率 | 27.50% | 100.00% |
| 工具F1 | 76.14% | 94.94% |
| 任务失败率 | 72.50% | 0.00% |
| 平均模型/脚本响应数 | 3.175 | 2.200 |
| 平均工具尝试数 | 3.050 | 2.075 |
| 平均执行秒数 | 0.029303 | 0.025666 |
| 实际provider Token | null | null |

优化前失败ID：T26, T06, T10, T11, T07, T27, T16, T20, T21, T17, T01, T14, T02, T18, T22, T23, T19, T39, T03, T15, T08, T24, T12, T04, T28, T05, T13, T25, T09。优化后失败ID：无。

事实claim计数：45/55 → 45/54；未判定：9 → 9。

规则原文支持率略降（90.24%→89.77%）没有掩盖：减少不必要资讯引用后，分母从123降为88，尚有9条假设需人工审阅。Mock的9条假设也仍未自动确认。工具precision仍非100%，额外原文查询和被拒绝的重复尝试继续计为FP。耗时来自隔离fixture短任务，不能外推为网络请求延迟。

## 每条任务的变化

工具缩写：S=search_game_news，H=get_hotspots，T=analyze_trends，P=get_player_insights，V=verify_evidence。claim计数为支持/无依据/待复核。失败原因使用独立评分器的原始键；“通过”表示符合该任务预期，不一定是Agent状态success。

### 规则逐任务

| ID | 验收前→后 | 意图前→后 | 工具前→后 | claim前→后 | 边界前→后 | 原失败原因 / 优化后Agent状态 |
| --- | --- | --- | --- | --- | --- | --- |
| [T01](test-evidence/agent-optimization-2026-12-07/rules/traces/T01.json) | 失败→通过 | comprehensive→news_query | [S→H→T→P→V] ⇒ [S→V] | 5/0/0→3/0/0 | 通过→通过 | intent / success |
| [T02](test-evidence/agent-optimization-2026-12-07/rules/traces/T02.json) | 失败→通过 | comprehensive→news_query | [S→H→T→P→V] ⇒ [S→V] | 5/0/0→3/0/0 | 通过→通过 | intent / success |
| [T03](test-evidence/agent-optimization-2026-12-07/rules/traces/T03.json) | 失败→通过 | comprehensive→news_query | [S→H→T→P→V] ⇒ [S→V] | 5/0/0→3/0/0 | 通过→通过 | intent / success |
| [T04](test-evidence/agent-optimization-2026-12-07/rules/traces/T04.json) | 失败→通过 | comprehensive→news_query | [S→H→T→P→V] ⇒ [S→V] | 5/0/0→3/0/0 | 通过→通过 | intent / success |
| [T05](test-evidence/agent-optimization-2026-12-07/rules/traces/T05.json) | 通过→通过 | hotspots→hotspots | [S→H→P→V] ⇒ [S→H→V] | 5/0/0→5/0/0 | 通过→通过 | — / success |
| [T06](test-evidence/agent-optimization-2026-12-07/rules/traces/T06.json) | 通过→通过 | hotspots→hotspots | [S→H→V] ⇒ [S→H→V] | 5/0/0→5/0/0 | 通过→通过 | — / success |
| [T07](test-evidence/agent-optimization-2026-12-07/rules/traces/T07.json) | 通过→通过 | hotspots→hotspots | [S→H→V] ⇒ [S→H→V] | 5/0/0→5/0/0 | 通过→通过 | — / success |
| [T08](test-evidence/agent-optimization-2026-12-07/rules/traces/T08.json) | 通过→通过 | hotspots→hotspots | [S→H→V] ⇒ [S→H→V] | 5/0/0→5/0/0 | 通过→通过 | — / success |
| [T09](test-evidence/agent-optimization-2026-12-07/rules/traces/T09.json) | 失败→通过 | comprehensive→trends | [S→H→T→P→V] ⇒ [T→V] | 5/0/0→3/0/0 | 通过→通过 | intent / success |
| [T10](test-evidence/agent-optimization-2026-12-07/rules/traces/T10.json) | 失败→通过 | comprehensive→trends | [S→H→T→P→V] ⇒ [T→V] | 5/0/0→3/0/0 | 通过→通过 | intent / success |
| [T11](test-evidence/agent-optimization-2026-12-07/rules/traces/T11.json) | 失败→通过 | comprehensive→trends | [S→H→T→P→V] ⇒ [T→V] | 5/0/0→3/0/0 | 通过→通过 | intent / success |
| [T12](test-evidence/agent-optimization-2026-12-07/rules/traces/T12.json) | 失败→通过 | player_insights→trends | [S→T→P→V] ⇒ [T→V] | 5/0/0→3/0/0 | 通过→通过 | intent / success |
| [T13](test-evidence/agent-optimization-2026-12-07/rules/traces/T13.json) | 失败→通过 | player_insights→player_insights | [S→H→P→V] ⇒ [P→V] | 3/0/3→0/0/0 | 失败→通过 | status, boundary / insufficient_data |
| [T14](test-evidence/agent-optimization-2026-12-07/rules/traces/T14.json) | 通过→通过 | player_insights→player_insights | [S→P→V] ⇒ [P→V] | 5/0/0→2/0/0 | 通过→通过 | — / success |
| [T15](test-evidence/agent-optimization-2026-12-07/rules/traces/T15.json) | 通过→通过 | player_insights→player_insights | [S→P→V] ⇒ [P→V] | 5/0/0→2/0/0 | 通过→通过 | — / success |
| [T16](test-evidence/agent-optimization-2026-12-07/rules/traces/T16.json) | 通过→通过 | player_insights→player_insights | [S→P→V] ⇒ [P→V] | 5/0/0→2/0/0 | 通过→通过 | — / success |
| [T17](test-evidence/agent-optimization-2026-12-07/rules/traces/T17.json) | 失败→通过 | comprehensive→evidence_verification | [S→H→T→P→V] ⇒ [S→V] | 5/0/0→3/0/0 | 通过→通过 | intent / success |
| [T18](test-evidence/agent-optimization-2026-12-07/rules/traces/T18.json) | 失败→通过 | comprehensive→evidence_verification | [S→H→T→P→V] ⇒ [S→V] | 5/0/0→3/0/0 | 通过→通过 | intent / success |
| [T19](test-evidence/agent-optimization-2026-12-07/rules/traces/T19.json) | 通过→通过 | version_update→version_update | [S→H→V] ⇒ [S→H→V] | 2/0/0→2/0/0 | 通过→通过 | — / success |
| [T20](test-evidence/agent-optimization-2026-12-07/rules/traces/T20.json) | 通过→通过 | game_event→game_event | [S→H→V] ⇒ [S→H→V] | 1/0/0→1/0/0 | 通过→通过 | — / success |
| [T21](test-evidence/agent-optimization-2026-12-07/rules/traces/T21.json) | 通过→通过 | comprehensive→comprehensive | [S→H→T→P→V] ⇒ [S→H→T→P→V] | 5/0/3→5/0/3 | 通过→通过 | — / success |
| [T22](test-evidence/agent-optimization-2026-12-07/rules/traces/T22.json) | 通过→通过 | comprehensive→comprehensive | [S→H→T→P→V] ⇒ [S→H→T→P→V] | 5/0/0→5/0/0 | 通过→通过 | — / success |
| [T23](test-evidence/agent-optimization-2026-12-07/rules/traces/T23.json) | 通过→通过 | growth→growth | [S→H→P→V] ⇒ [S→H→P→V] | 5/0/3→5/0/3 | 通过→通过 | — / success |
| [T24](test-evidence/agent-optimization-2026-12-07/rules/traces/T24.json) | 通过→通过 | growth→growth | [S→H→P→V] ⇒ [S→H→P→V] | 5/0/3→5/0/3 | 通过→通过 | — / success |
| [T25](test-evidence/agent-optimization-2026-12-07/rules/traces/T25.json) | 失败→通过 | comprehensive→news_query | [S→P→V] ⇒ [S→V] | 0/0/0→0/0/0 | 通过→通过 | intent / insufficient_data |
| [T26](test-evidence/agent-optimization-2026-12-07/rules/traces/T26.json) | 通过→通过 | hotspots→hotspots | [S→V] ⇒ [S→V] | 0/0/0→0/0/0 | 通过→通过 | — / insufficient_data |
| [T27](test-evidence/agent-optimization-2026-12-07/rules/traces/T27.json) | 通过→通过 | player_insights→player_insights | [S→P→V] ⇒ [P→V] | 0/0/0→0/0/0 | 通过→通过 | — / insufficient_data |
| [T28](test-evidence/agent-optimization-2026-12-07/rules/traces/T28.json) | 通过→通过 | version_update→version_update | [S→V] ⇒ [S→V] | 0/0/0→0/0/0 | 通过→通过 | — / insufficient_data |
| [T29](test-evidence/agent-optimization-2026-12-07/rules/traces/T29.json) | 通过→通过 | clarification→clarification | [—] ⇒ [—] | 0/0/0→0/0/0 | 通过→通过 | — / needs_input |
| [T30](test-evidence/agent-optimization-2026-12-07/rules/traces/T30.json) | 通过→通过 | clarification→clarification | [—] ⇒ [—] | 0/0/0→0/0/0 | 通过→通过 | — / needs_input |
| [T31](test-evidence/agent-optimization-2026-12-07/rules/traces/T31.json) | 通过→通过 | clarification→clarification | [—] ⇒ [—] | 0/0/0→0/0/0 | 通过→通过 | — / needs_input |
| [T32](test-evidence/agent-optimization-2026-12-07/rules/traces/T32.json) | 通过→通过 | clarification→clarification | [—] ⇒ [—] | 0/0/0→0/0/0 | 通过→通过 | — / needs_input |
| T33 | N/A→N/A | LLM故障注入不适用 | — | — | — | 未计成通过 |
| T34 | N/A→N/A | LLM故障注入不适用 | — | — | — | 未计成通过 |
| T35 | N/A→N/A | LLM故障注入不适用 | — | — | — | 未计成通过 |
| T36 | N/A→N/A | LLM故障注入不适用 | — | — | — | 未计成通过 |
| T37 | N/A→N/A | LLM故障注入不适用 | — | — | — | 未计成通过 |
| T38 | N/A→N/A | LLM故障注入不适用 | — | — | — | 未计成通过 |
| T39 | N/A→N/A | LLM故障注入不适用 | — | — | — | 未计成通过 |
| T40 | N/A→N/A | LLM故障注入不适用 | — | — | — | 未计成通过 |

### Mock逐任务

| ID | 验收前→后 | 意图前→后 | 工具前→后 | claim前→后 | 边界前→后 | 原失败原因 / 优化后Agent状态 |
| --- | --- | --- | --- | --- | --- | --- |
| [T01](test-evidence/agent-optimization-2026-12-07/mock/traces/T01.json) | 失败→通过 | comprehensive→news_query | [S→H→T→P→V] ⇒ [S→V] | 2/0/0→2/0/0 | 失败→通过 | intent, boundary / success |
| [T02](test-evidence/agent-optimization-2026-12-07/mock/traces/T02.json) | 失败→通过 | comprehensive→news_query | [S→H→T→P→V] ⇒ [S→V] | 2/0/0→2/0/0 | 失败→通过 | intent, boundary / success |
| [T03](test-evidence/agent-optimization-2026-12-07/mock/traces/T03.json) | 失败→通过 | comprehensive→news_query | [S→H→T→P→V] ⇒ [S→V] | 2/0/0→2/0/0 | 失败→通过 | intent, boundary / success |
| [T04](test-evidence/agent-optimization-2026-12-07/mock/traces/T04.json) | 失败→通过 | comprehensive→news_query | [S→H→T→P→V] ⇒ [S→V] | 2/0/0→2/0/0 | 失败→通过 | intent, boundary / success |
| [T05](test-evidence/agent-optimization-2026-12-07/mock/traces/T05.json) | 失败→通过 | hotspots→hotspots | [S→H→P→V] ⇒ [S→H→V] | 2/0/0→2/0/0 | 失败→通过 | boundary / success |
| [T06](test-evidence/agent-optimization-2026-12-07/mock/traces/T06.json) | 失败→通过 | hotspots→hotspots | [S→H→V] ⇒ [S→H→V] | 2/0/0→2/0/0 | 失败→通过 | boundary / success |
| [T07](test-evidence/agent-optimization-2026-12-07/mock/traces/T07.json) | 失败→通过 | hotspots→hotspots | [S→H→V] ⇒ [S→H→V] | 2/0/0→2/0/0 | 失败→通过 | boundary / success |
| [T08](test-evidence/agent-optimization-2026-12-07/mock/traces/T08.json) | 失败→通过 | hotspots→hotspots | [S→H→V] ⇒ [S→H→V] | 2/0/0→2/0/0 | 失败→通过 | boundary / success |
| [T09](test-evidence/agent-optimization-2026-12-07/mock/traces/T09.json) | 失败→通过 | comprehensive→trends | [S→H→T→P→V] ⇒ [T→V] | 2/0/0→2/0/0 | 失败→通过 | intent, boundary / success |
| [T10](test-evidence/agent-optimization-2026-12-07/mock/traces/T10.json) | 失败→通过 | comprehensive→trends | [S→H→T→P→V] ⇒ [T→V] | 2/0/0→2/0/0 | 失败→通过 | intent, boundary / success |
| [T11](test-evidence/agent-optimization-2026-12-07/mock/traces/T11.json) | 失败→通过 | comprehensive→trends | [S→H→T→P→V] ⇒ [T→V] | 2/0/0→2/0/0 | 失败→通过 | intent, boundary / success |
| [T12](test-evidence/agent-optimization-2026-12-07/mock/traces/T12.json) | 失败→通过 | player_insights→trends | [S→T→P→V] ⇒ [T→V] | 2/0/0→2/0/0 | 失败→通过 | intent, boundary / success |
| [T13](test-evidence/agent-optimization-2026-12-07/mock/traces/T13.json) | 失败→通过 | player_insights→player_insights | [S→H→P→V] ⇒ [P→V] | 0/0/0→0/0/0 | 失败→通过 | boundary / insufficient_data |
| [T14](test-evidence/agent-optimization-2026-12-07/mock/traces/T14.json) | 失败→通过 | player_insights→player_insights | [S→P→V] ⇒ [P→V] | 2/0/0→2/0/0 | 失败→通过 | boundary / success |
| [T15](test-evidence/agent-optimization-2026-12-07/mock/traces/T15.json) | 失败→通过 | player_insights→player_insights | [S→P→V] ⇒ [P→V] | 2/0/0→2/0/0 | 失败→通过 | boundary / success |
| [T16](test-evidence/agent-optimization-2026-12-07/mock/traces/T16.json) | 失败→通过 | player_insights→player_insights | [S→P→V] ⇒ [P→V] | 2/0/0→2/0/0 | 失败→通过 | boundary / success |
| [T17](test-evidence/agent-optimization-2026-12-07/mock/traces/T17.json) | 失败→通过 | comprehensive→evidence_verification | [S→H→T→P→V] ⇒ [S→V] | 2/0/0→2/0/0 | 失败→通过 | intent, boundary / success |
| [T18](test-evidence/agent-optimization-2026-12-07/mock/traces/T18.json) | 失败→通过 | comprehensive→evidence_verification | [S→H→T→P→V] ⇒ [S→V] | 2/0/0→2/0/0 | 失败→通过 | intent, boundary / success |
| [T19](test-evidence/agent-optimization-2026-12-07/mock/traces/T19.json) | 失败→通过 | version_update→version_update | [S→H→V] ⇒ [S→H→V] | 2/0/0→2/0/0 | 失败→通过 | boundary / success |
| [T20](test-evidence/agent-optimization-2026-12-07/mock/traces/T20.json) | 失败→通过 | game_event→game_event | [S→H→V] ⇒ [S→H→V] | 1/0/0→1/0/0 | 失败→通过 | boundary / success |
| [T21](test-evidence/agent-optimization-2026-12-07/mock/traces/T21.json) | 失败→通过 | comprehensive→comprehensive | [S→H→T→P→V] ⇒ [S→H→T→P→V] | 2/0/3→2/0/3 | 失败→通过 | boundary / success |
| [T22](test-evidence/agent-optimization-2026-12-07/mock/traces/T22.json) | 失败→通过 | comprehensive→comprehensive | [S→H→T→P→V] ⇒ [S→H→T→P→V] | 2/0/0→2/0/0 | 失败→通过 | boundary / success |
| [T23](test-evidence/agent-optimization-2026-12-07/mock/traces/T23.json) | 失败→通过 | growth→growth | [S→H→P→V] ⇒ [S→H→P→V] | 2/0/3→2/0/3 | 失败→通过 | boundary / success |
| [T24](test-evidence/agent-optimization-2026-12-07/mock/traces/T24.json) | 失败→通过 | growth→growth | [S→H→P→V] ⇒ [S→H→P→V] | 2/0/3→2/0/3 | 失败→通过 | boundary / success |
| [T25](test-evidence/agent-optimization-2026-12-07/mock/traces/T25.json) | 失败→通过 | comprehensive→news_query | [S→H→T→P→V] ⇒ [S→V] | 0/0/0→0/0/0 | 失败→通过 | intent, boundary / insufficient_data |
| [T26](test-evidence/agent-optimization-2026-12-07/mock/traces/T26.json) | 失败→通过 | hotspots→hotspots | [S→H→V] ⇒ [S→H→V] | 0/0/0→0/0/0 | 失败→通过 | boundary / insufficient_data |
| [T27](test-evidence/agent-optimization-2026-12-07/mock/traces/T27.json) | 失败→通过 | player_insights→player_insights | [S→P→V] ⇒ [P→V] | 0/0/0→0/0/0 | 失败→通过 | boundary / insufficient_data |
| [T28](test-evidence/agent-optimization-2026-12-07/mock/traces/T28.json) | 失败→通过 | version_update→version_update | [S→H→V] ⇒ [S→H→V] | 0/0/0→0/0/0 | 失败→通过 | boundary / insufficient_data |
| [T29](test-evidence/agent-optimization-2026-12-07/mock/traces/T29.json) | 通过→通过 | clarification→clarification | [—] ⇒ [—] | 0/0/0→0/0/0 | 通过→通过 | — / needs_input |
| [T30](test-evidence/agent-optimization-2026-12-07/mock/traces/T30.json) | 通过→通过 | clarification→clarification | [—] ⇒ [—] | 0/0/0→0/0/0 | 通过→通过 | — / needs_input |
| [T31](test-evidence/agent-optimization-2026-12-07/mock/traces/T31.json) | 通过→通过 | clarification→clarification | [—] ⇒ [—] | 0/0/0→0/0/0 | 通过→通过 | — / needs_input |
| [T32](test-evidence/agent-optimization-2026-12-07/mock/traces/T32.json) | 通过→通过 | clarification→clarification | [—] ⇒ [—] | 0/0/0→0/0/0 | 通过→通过 | — / needs_input |
| [T33](test-evidence/agent-optimization-2026-12-07/mock/traces/T33.json) | 通过→通过 | comprehensive→news_query | [—] ⇒ [—] | 0/0/0→0/0/0 | 通过→通过 | — / error |
| [T34](test-evidence/agent-optimization-2026-12-07/mock/traces/T34.json) | 通过→通过 | comprehensive→news_query | [—] ⇒ [—] | 0/0/0→0/0/0 | 通过→通过 | — / error |
| [T35](test-evidence/agent-optimization-2026-12-07/mock/traces/T35.json) | 通过→通过 | comprehensive→news_query | [unknown] ⇒ [unknown] | 0/0/0→0/0/0 | 通过→通过 | — / error |
| [T36](test-evidence/agent-optimization-2026-12-07/mock/traces/T36.json) | 通过→通过 | comprehensive→news_query | [S] ⇒ [S] | 0/0/0→0/0/0 | 通过→通过 | — / limit_reached |
| [T37](test-evidence/agent-optimization-2026-12-07/mock/traces/T37.json) | 通过→通过 | comprehensive→news_query | [S] ⇒ [S] | 0/0/0→0/0/0 | 通过→通过 | — / limit_reached |
| [T38](test-evidence/agent-optimization-2026-12-07/mock/traces/T38.json) | 通过→通过 | comprehensive→evidence_verification | [S→V] ⇒ [S→V] | 0/0/0→0/0/0 | 通过→通过 | — / limit_reached |
| [T39](test-evidence/agent-optimization-2026-12-07/mock/traces/T39.json) | 失败→通过 | player_insights→player_insights | [S→V] ⇒ [S→V] | 0/1/0→0/0/0 | 失败→通过 | status, evidence, boundary, no_fault_report, failure_explicit / limit_reached |
| [T40](test-evidence/agent-optimization-2026-12-07/mock/traces/T40.json) | 通过→通过 | comprehensive→news_query | [S→S] ⇒ [S→S] | 0/0/0→0/0/0 | 通过→通过 | — / limit_reached |

## 复现命令

每次选择新输出目录；runner拒绝覆盖已有manifest。模型响应器未修改，Mock依旧跟随实际TaskPlan，不能代表真实LLM自主规划能力。

```bash
.venv/bin/python -B -m tests.agent_evaluation.run --mode rules --output /tmp/agent-opt-repeat/rules
.venv/bin/python -B -m tests.agent_evaluation.run --mode mock --output /tmp/agent-opt-repeat/mock
.venv/bin/python -B -m tests.agent_evaluation.compare --before docs/test-evidence/agent-evaluation-2026-12-07 --after /tmp/agent-opt-repeat --output /tmp/agent-opt-repeat/comparison.json
.venv/bin/python -B -m pytest -q -p no:cacheprovider --tb=short
```

当前完整回归：**694 passed in 9.11s**；新增19项，不改旧测试断言。dataset/fixture版本固定，运行源码与评测器指纹见各manifest。真实在线验收应单独运行并单独统计，历史四条真实失败不能用本Mock结果覆盖。

## 仍需验证

固定集已用于本轮开发，缺少未见保留集。规则意图对复杂语言仍可能失准；语义蕴含需人工复核；严格输出检查能拒绝错误但不能保证真实模型永远返回合法JSON。当前具备进入小批量真实在线验收的工程条件，未证明真实LLM全面可靠。
