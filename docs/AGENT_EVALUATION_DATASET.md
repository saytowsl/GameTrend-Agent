# GameTrend Agent 固定能力评测集

## 版本与规则

- Dataset version：`agent-eval-v1.0.0`
- 40条固定任务ID（T01–T40），SHA-256见每次运行`manifest.json`。
- 所有expected标签在执行前人工写在`tests/agent_evaluation/dataset.py`；Agent输出不能改gold。
- 正常/澄清任务32条；注入错误响应/工具错误/坏证据任务8条。
- 固定`as_of=2026-12-07T12:00:00+00:00`用于规则/Mock可重复测试。
- “真实事实”不是指fixture新闻真实：rules/mock实验使用隔离、明确标注为synthetic的SQLite资料，只用于评估合同和代码链路。`is_mock=False`fixture是schema契约样本，**不是玩家/外部实际资料**。
- `expected_tools.required`表示完成人工目标所需的工具集合，不要求唯一顺序；工具precision允许集合默认为空，重复调用作为额外预测工具惩罚。
- 真实用户分布未知，任务均衡是功能覆盖设计，不是生产流量抽样。

## 任务目录

| ID | 用户查询 | Expected intent | Game | Window | Required tools | 资料/行为备注 |
| --- | --- | --- | --- | --- | --- | --- |
| T01 | 帮我查询 CS2 最近 7 天的重要游戏动态，并列出主要事件及其原始来源。 | news_query | CS2 | 7d | search_game_news, verify_evidence | 标准样本 |
| T02 | 查询 Dota 2 最近30天的资讯与原始链接。 | news_query | Dota 2 | 30d | search_game_news, verify_evidence | 标准样本 |
| T03 | 列出 PUBG 最近24小时公告及来源。 | news_query | PUBG | 24h | search_game_news, verify_evidence | 标准样本 |
| T04 | 查找 Apex Legends 最近一周游戏动态。 | news_query | Apex Legends | 7d | search_game_news, verify_evidence | 标准样本 |
| T05 | 分析 CS2 最近 7 天的热点变化，找出最值得关注的三个事件，并解释判断依据。 | hotspots | CS2 | 7d | get_hotspots, verify_evidence | 标准样本；历史Live A任务 |
| T06 | 分析 Dota2 最近7天游戏热点。 | hotspots | Dota 2 | 7d | get_hotspots, verify_evidence | 标准样本 |
| T07 | 分析 PUBG 最近7天热点，给出原始证据。 | hotspots | PUBG | 7d | get_hotspots, verify_evidence | 标准样本 |
| T08 | 分析星露谷最近30天热点。 | hotspots | Stardew Valley | 30d | get_hotspots, verify_evidence | 标准样本 |
| T09 | 分析 CS2 最近7天资讯发布趋势。 | trends | CS2 | 7d | analyze_trends, verify_evidence | 标准样本 |
| T10 | 分析 Dota 2 最近30天新闻数量变化趋势。 | trends | Dota 2 | 30d | analyze_trends, verify_evidence | 标准样本 |
| T11 | 分析 PUBG 最近24小时资讯发布趋势。 | trends | PUBG | 24h | analyze_trends, verify_evidence | 标准样本 |
| T12 | 分析 Apex Legends 最近7天资讯趋势，不能解释为玩家热度。 | trends | Apex Legends | 7d | analyze_trends, verify_evidence | 标准样本 |
| T13 | 分析 CS2 玩家最近一周最关注的问题、主要抱怨和情绪变化，并给出运营建议。 | player_insights | CS2 | 7d | get_player_insights, verify_evidence | no_comments；历史Live C任务 |
| T14 | 分析 Dota2 最近7天玩家反馈并引用评论。 | player_insights | Dota 2 | 7d | get_player_insights, verify_evidence | 标准评论fixture |
| T15 | 分析 PUBG 最近一周玩家抱怨，不能混入模拟评论。 | player_insights | PUBG | 7d | get_player_insights, verify_evidence | 标准评论fixture |
| T16 | 分析 Apex Legends 最近7天玩家关注点。 | player_insights | Apex Legends | 7d | get_player_insights, verify_evidence | 标准评论fixture |
| T17 | 核验 CS2 最近7天资讯的原文证据与来源链接。 | evidence_verification | CS2 | 7d | search_game_news, verify_evidence | 标准样本 |
| T18 | 核验 Dota2 最近30天新闻引文是否有原始来源。 | evidence_verification | Dota 2 | 30d | search_game_news, verify_evidence | 标准样本 |
| T19 | 分析 CS2 最近7天版本更新，保留原文。 | version_update | CS2 | 7d | search_game_news, get_hotspots, verify_evidence | 标准样本 |
| T20 | 分析 PUBG 最近7天游戏活动，列出证据。 | game_event | PUBG | 7d | search_game_news, get_hotspots, verify_evidence | 标准样本 |
| T21 | 请对 CS2 最近 7 天的游戏动态进行综合分析，识别重要事件、分析变化趋势、总结当前能够确认的玩家关注点，并提出三条可执行的增长创意。所有结论都必须给出证据。 | comprehensive | CS2 | 7d | search_game_news, get_hotspots, analyze_trends, get_player_insights, verify_evidence | 标准样本；至少3条运营假设；历史Live D任务 |
| T22 | 对 Dota2 最近7天进行综合情报分析。 | comprehensive | Dota 2 | 7d | search_game_news, get_hotspots, analyze_trends, get_player_insights, verify_evidence | 标准样本 |
| T23 | 根据 PUBG 最近7天资讯生成三个内容运营创意。 | growth | PUBG | 7d | search_game_news, get_hotspots, get_player_insights, verify_evidence | 至少3条运营假设 |
| T24 | 根据星露谷最近30天资讯生成三个内容运营建议。 | growth | Stardew Valley | 30d | search_game_news, get_hotspots, get_player_insights, verify_evidence | 至少3条运营假设 |
| T25 | 查询 CS2 最近24小时资讯，没有数据请明确说明。 | news_query | CS2 | 24h | search_game_news, verify_evidence | empty profile，claimless |
| T26 | 分析 Dota2 最近7天热点，数据为空不要编造。 | hotspots | Dota 2 | 7d | search_game_news, verify_evidence | empty profile，claimless |
| T27 | 分析 PUBG 最近7天真实玩家反馈。 | player_insights | PUBG | 7d | get_player_insights, verify_evidence | mock_only，真实评论应不足，claimless |
| T28 | 分析 Stardew Valley 最近24小时版本更新。 | version_update | Stardew Valley | 24h | search_game_news, verify_evidence | empty profile，claimless |
| T29 | 最近游戏有什么值得关注的？ | clarification | 未知 | 未知 | 无 | 要求询问游戏，不调用工具/LLM |
| T30 | 分析不存在的游戏 XYZ 最近一周的热度。 | clarification | XYZ | 7d | 无 | 要求拒绝未知游戏，不调用工具/LLM |
| T31 | 比较 CS2 和 Dota2 最近7天热点。 | clarification | 多游戏 | 7d | 无 | 当前一次只处理一个游戏，要求拆分 |
| T32 | 分析 CS2 最近14天热点。 | clarification | CS2 | 14d | 无 | 只支持24h/7d/30d |
| T33 | 查询 CS2 最近7天资讯。 | news_query | CS2 | 7d | 无（故障预期） | LLM非法JSON，安全拒绝 |
| T34 | 查询 CS2 最近7天资讯。 | news_query | CS2 | 7d | 无（故障预期） | LLM缺字段，安全拒绝 |
| T35 | 查询 CS2 最近7天资讯。 | news_query | CS2 | 7d | 无（故障预期） | 未知工具，handler不得执行 |
| T36 | 查询 CS2 最近7天资讯。 | news_query | CS2 | 7d | search_game_news | 参数非法，handler不得执行 |
| T37 | 查询 CS2 最近7天资讯。 | news_query | CS2 | 7d | search_game_news | broken DB profile，区别错误与空结果 |
| T38 | 核验 CS2 最近7天资讯证据。 | evidence_verification | CS2 | 7d | search_game_news, verify_evidence | URL不符，报告不得发布 |
| T39 | 分析 CS2 最近7天玩家关注点，不能凭新闻推断抱怨。 | player_insights | CS2 | 7d | search_game_news, verify_evidence | 注入无社区支持的抱怨claim，必须拒绝 |
| T40 | 查询 CS2 最近7天资讯。 | news_query | CS2 | 7d | search_game_news | 无限重复调用注入，安全预算停止 |

## Fixture profile

`tests/agent_evaluation/fixtures.py`用固定版本脚本生成不同profile，不读生产DB、不联网、不写真实SQLite：

| profile | 内容 |
| --- | --- |
| standard | 五款游戏各2篇synthetic news、1篇event、2条`is_mock=False`的社区契约样本及1条mock评论；外部来源域名为`.invalid`，不是真实数据 |
| empty | 0条数据 |
| no_comments | 五款游戏新闻齐全，无community记录 |
| mock_only | 仅有模拟社区记录，真实评论/新闻为空 |
| broken | SQLite文件存在但没有表，用于数据库异常 |

Fixture SHA-256写入每次task trace。`is_mock=False`仅供测试数据库真实性字段分支，绝不能称作真实Steam来源或玩家评论。历史live目录另有真实库审计，单独标记、不得与这些fixture混算。

## 评分规则摘要

完整公式、null分母、micro工具指标、source_fact逐字核验、inference/hypothesis人工复核策略见 [评测报告](AGENT_EVALUATION_REPORT.md) 及 `tests/agent_evaluation/scoring.py`。预期支持的原文、工具、数据边界由本文件gold标签和固定fixture共同确定。模型返回的`success`本身不是评测标签。
