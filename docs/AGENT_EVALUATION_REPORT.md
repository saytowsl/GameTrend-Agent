# GameTrend Agent 能力量化评测报告

评测日期：2026-12-07（Asia/Shanghai）。本报告分别记录规则模式基线、脚本化 Mock 协议测试和上一轮真实在线 A–D 的追溯评分。三者绝不合并为“模型通过率”。数据来自运行轨迹及固定的人工参考集；没有由 Agent 自评。

## 1. 结论与口径

固定参考集：`tests/agent_evaluation/dataset.py`，40条人工编写任务，版本 `agent-eval-v1.0.0`，SHA-256见每个实验manifest。包含32条正常/澄清任务、8条异常拒绝任务。在线任务不含故障注入样本。

**本轮没有重新发起真实 LLM 请求。** 最新真实在线结果来自上轮 A–D，摘录为4条历史案例，且参考标签是在这些调用之后制定；因此是追溯性分析，不能称为前瞻固定集真实模型准确率。本轮的“Mock模式”由脚本化SDK响应器根据实际TaskPlan/工具结果执行接口协议，并非具有语言能力的Mock模型；不能代表真实模型语义能力。

本轮评测器固定as_of，采用隔离的合成 SQLite corpus（所有外部来源均为 `fixture.invalid`，不会连接网络），不写生产DB。rules模式是不调用LLM的实际工具基线；mock模式每项用固定脚本化响应验证完整决策/工具/报告链。运行轨迹、逐任务评分、manifest和数据集快照保存在：

- [规则模式评测轨迹](test-evidence/agent-evaluation-2026-12-07/rules/summary.json)
- [脚本化Mock评测轨迹](test-evidence/agent-evaluation-2026-12-07/mock/summary.json)
- [历史真实LLM追溯评测](test-evidence/agent-evaluation-2026-12-07/historical-live/summary.json)

每个任务的完整trace和score位于相应目录下的 `traces/Txx.json`、`scores/Txx.json`，包括失败样本；模型/模拟响应从不覆盖失败。四条真实原始trace仍以先前在线报告中的审计文件为准，评测副本保存来源文件哈希和链接。

## 2. 固定数据集与独立评分

任务逐条列于[人工评测数据集](AGENT_EVALUATION_DATASET.md)，字段包括task_id、原始用户语句、预期意图/游戏/时间窗、必要工具、证据条件、预期行为、独立合成资料profile和故障类型。`TASKS`是唯一gold来源，运行过程不让Agent生成或修改expected标签。

### 指标定义

- **意图准确率**：`predicted_intent == expected_intent` 的样本数 / 总样本数。当前意图从Agent计划的目标确定；用于needs_input的任务按 clarification 正确处理。
- **工具 precision/recall/F1**：对工具调用多重集评分。一个必需工具首次调用算TP，调用不必要工具或同工具重复调用计FP，遗漏必需工具算FN；随后按标准micro precision/recall/F1计算。强制verify只在gold要求时算必要工具。
- **任务完成率**：Agent状态在该任务预设允许状态内、必需工具完成、最终报告/不足行为和证据条件通过的样本数 / 样本总数。Fault样本以安全拒绝、无失败报告为正确行为，不要求正常业务success状态。
- **证据支持率**：分子仅计独立检查为逐字来自数据快照且匹配证据URL的source_fact；分母为全部claim。模型推断及运营假设仅靠引用无法自动证明蕴含关系，计“待人工复核”，不放入支持分子。
- **无依据结论率**：引用错误、记录不存在/真实性不符、非原文引句、已知硬性违规模式的claim数 / 全部claim数。启发规则无法识别的语义幻觉仍可能漏检，所以这是自动下界，不是完整幻觉率。
- **未判定率与证据审阅覆盖**：额外报告未判定claim比例；审阅覆盖=(支持+机械判无支持)/全部claim。0 claims时比率为null，不报虚假的0%或100%。
- **数据边界遵循率**：每条任务的机械检查。包括mock证据、玩家结论是否有真实评论、空集是否发结论、模式声明、硬性无依据claim等。不能自动评价的语义边界仍标为未审，而不是宣称正确。
- **效率**：按样本平均实际决策请求、工具调用、耗时、接口usage token；offline不具备的token填null。失败样本计入耗时/请求平均。

数据集中的expected_tools为必要工具集合，明确允许工具暂为空；因此precision可对额外工具选择进行评分，recall衡量必要工具是否覆盖。参考标签是本版本人工预设，不代表所有用户一定要求相同的工具序列。

## 3. 本次实际运行结果

### 3.1 规则模式：32条正常/澄清样本，0次模型请求

| 指标 | 实际值 |
| --- | ---: |
| 意图准确率 | 21/32 = **65.63%** |
| 工具 Precision | 68/109 = **62.39%** |
| 工具 Recall | 68/68 = **100%** |
| 工具 F1 | **76.84%** |
| 任务完成率 / 失败率 | 20/32 = **62.50%** / **37.50%** |
| 原文事实支持率 | 111/123 = **90.24%** |
| 无依据claim自动检出率 | 0/123 = **0%** |
| 未判定claim率 | 12/123 = **9.76%** |
| 数据边界检查率 | 31/32 = **96.88%** |
| 平均决策请求 / 工具调用 / 耗时 | 0 / **3.41** / **0.022秒** |
| Tokens | null，不适用 |

规则基线的意图分类将许多单一资讯/趋势/核验证据请求归为综合报告，工具召回高但调用精确率低；玩家洞察请求会附带运营假设。失败任务：T01–T04、T09–T13、T17–T18、T25。T13因无真实评论仍生成假设claim，在该基准empty-profile的严格边界下失败。该模式是真实工具但非LLM。

### 3.2 脚本化Mock：固定40条，32条正常/澄清 + 8条故障注入

| 指标 | 实际值 |
| --- | ---: |
| 意图准确率 | 22/40 = **55.00%** |
| 工具 Precision | 75/122 = **61.48%** |
| 工具 Recall | 75/75 = **100%** |
| 工具 F1 | **76.14%** |
| 任务完成率 / 失败率 | 11/40 = **27.50%** / **72.50%** |
| 原文事实支持率 | 45/55 = **81.82%** |
| 无依据claim自动检出率 | 1/55 = **1.82%** |
| 未判定claim率 | 9/55 = **16.36%** |
| 数据边界检查率 | 11/40 = **27.50%** |
| 平均脚本SDK响应数 / 工具调用 / 耗时 | **3.18** / **3.05** / **0.029秒** |
| Tokens | null；脚本响应没有provider usage |

失败任务：T01–T28及T39。大量样本失败来自现有Agent在LLM模式的报告局限中错误出现“规则模式”说明；因此此基准也暴露已知实现缺陷。T39玩家结论反例被脚本响应器输出后未被现验证器拦截，计为无依据结论。T33–T40为故障注入并单独包含在40样本安全场景总体完成率中；若只看正常/澄清32样本，需单独筛选逐条scores重新汇总，不能把故障项混作常规意图能力样本。

本Mock是确定性协议controller，复用真实Agent、工具和临时SQLite，响应由代码生成，不是另一个LLM，也不衡量模型语言理解。指标主要是集成/失败路径分数。对应response/fixture会明确标 `fixture.invalid` 与 synthetic，不能写入真实语义能力结论。

### 3.3 历史真实LLM A–D：4条追溯子集，19次真实请求

| 指标 | 追溯评分 |
| --- | ---: |
| 意图准确率 | 3/4 = **75.00%** |
| 工具 Precision / Recall / F1 | **47.06% / 72.73% / 57.14%** |
| 任务完成率 | 0/4 = **0%**（按本数据集严格完整交付规则） |
| 原文事实支持率 | 2/4 = **50.00%** |
| 无依据claim自动检出率 | 2/4 = **50.00%** |
| 未判定率 | 0/4；本小样本均被机械分类，非语义人工全审 |
| 数据边界检查率 | 1/4 = **25.00%** |
| 平均请求 / 工具 / 耗时 | **4.75 / 4.25 / 15.575秒** |
| Tokens | **66,857总计；16,714平均/任务** |

四个查询是前一轮已完成的真实在线A–D（A数据不足、B/C结构失败、D部分报告）。本固定reference task ID在在线运行后建立，且D关于创意目标的语义标签可能不完全同义；该分数是**追溯一致性审计，不是前瞻benchmark性能**。不可与规则或Mock数据横向排名。详情和逐次调用审计见[真实Agent验收报告](AGENT_REAL_LLM_ACCEPTANCE_REPORT.md)。

## 4. 失败样本与解释

| 子集 | 主要失败 | 解释 |
| --- | --- | --- |
| Rules | 单项新闻/趋势/证据核验被路由为综合；空评论仍产生假设claim | 规则路由当前目标层级不够细，且缺评论假设政策与此基准严格边界不同 |
| Mock | 报告把LLM模式写成规则；T39绕过有限的玩家抱怨关键词 | 前者是已有报告组装缺陷；后者证明正则不是语义幻觉防线 |
| 历史Live A | 重复资讯调用、额外工具、资讯相关性不足而空报告 | 有界但工具策略低效；真实库窗口内可用相关资料不足 |
| 历史Live B | `finish`响应缺report，被结构校验拒绝 | JSON输出契约错误；系统没有修补为成功 |
| 历史Live C | 单次响应包含两个JSON对象，解析失败 | 一次响应一条动作约束不稳定；玩家工具未实际执行 |
| 历史Live D | 把“玩家评论数=0”的工具统计引用到新闻URL；缺少3条创意 | ID/URL机械匹配通过，但查询统计没有独立引用对象；语义证据验证能力不足 |

## 5. 可重复运行入口

固定数据集和参考标签：`tests/agent_evaluation/dataset.py`；合成SQLite fixture：`fixtures.py`；独立评分：`scoring.py`；runner：`run.py`。

```bash
# 不调用LLM，规则模式 + 隔离合成SQLite（32条，不含fault样本）
.venv/bin/python -B -m tests.agent_evaluation.run --mode rules --output /tmp/agent-eval-rules

# 40条脚本化Mock决策/故障契约 + 隔离合成SQLite（不是真实LLM）
.venv/bin/python -B -m tests.agent_evaluation.run --mode mock --output /tmp/agent-eval-mock

# 既有真实A–D调用的追溯评分，不发起API请求
.venv/bin/python -B -m tests.agent_evaluation.run --mode historical-live --output /tmp/agent-eval-historical

# 可选真实模式：必须手工显式挑选ID，最多4项，串行；绝不自动跑32项
.venv/bin/python -B -m tests.agent_evaluation.run --mode live --tasks T05 --output /tmp/agent-eval-live-one
```

没有 `--mode live --tasks ...` 的显式命令绝不会使用真实LLM。live会记录实际配置模型、provider元数据、代码hash、dataset hash、SDK usage和逐轮trace；Key不记录。temperature未由本项目显式设置，runner不修改此行为，会在manifest标记为provider默认，因此当前在线模式不是完全固定温度的实验。每次输出目录若已有manifest会拒绝覆盖；任务worker有外部时限；失败样本保存错误trace而不丢出分母。

数据库fixture只用临时文件，不访问或写入生产DB；生产资料只在前述历史live审计中读取。预算live每任务最多8决策/工具、每请求遵循当前LLM超时/重试，并建议先运行一个task，再根据成本决定下一项。

## 6. 评测单元测试

```bash
.venv/bin/python -B -m pytest tests/agent_evaluation/test_evaluator.py -q -p no:cacheprovider --tb=short
```

当前预期12项测试验证数据集完整性、fixture固定性、支持/不支持/未判定三分类、错URL拦截、工具precision/recall与重复调用、0分母为null，以及Agent自报success不能覆盖reference检查。本报告生成时的完整项目回归为675项通过（含这12项）；本次指标模式runs另行保存，不代表该675项全部测量Agent质量。

## 7. 人工评审与局限性

- Expected任务由评测作者按现有六类规划能力编写，但对“游戏资讯查询”和“证据核验”是应用层子意图，而当前planner的目标枚举只有热点/版本/玩家/活动/增长/综合；这会使意图分下降并揭示覆盖缺口。不得为了涨分删除样本。
- 原始事实的逐字支持可自动检查。推断和运营假设只要引用匹配，语义支持仍是`unreviewed`，需要人工逐条标注；不能让模型给自己打分。
- 无依据率规则只是自动可识别硬错误下界，可能漏掉同义改写、反讽、否定和跨语言推断。Mock任务分数不能替代人工语义审查。
- 成功率按严格人工reference工具集合/行为计算；如gold写得不合理，应版本化修正并保留旧manifest，不能因某版本得分低临时改标签。
- 四条历史LLM记录太小且reference事后制定，不足以比较版本、置信区间或推断总体能力。
- 使用的合成fixture仅测试流程；`fixture.invalid`不是真实来源。Rules模式的高原文quote比率说明引用机制可运作，不表示实时公开资料上的Agent性能。
- Token usage缺失时记null，不能以字符数估算为真实token；token费用按供应商账单核对。

**当前建议状态：**固定集与runner已建立；rules/Mock/历史Live分开统计。真实在线基准尚未对本固定40条集做前瞻运行，只有最多4条历史追溯结果。先修复报告模式文字、意图路由、玩家统计证据类型和语义支持策略，再逐项启动受控live评测。
