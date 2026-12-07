# GameTrend Agent

**面向游戏运营与社区分析的热点监测、证据核验与 AI 情报工作台。**

![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/UI-Streamlit-FF4B4B?logo=streamlit&logoColor=white)
![SQLite](https://img.shields.io/badge/Storage-SQLite-003B57?logo=sqlite&logoColor=white)
![Tests](https://img.shields.io/badge/Tests-719%20passed-76B900)

从 Steam / RSS 获取游戏资讯，将资讯、社区内容统一存入 SQLite，再通过热点聚合、信息价值评分和有证据约束的单 Agent，形成可追溯的分析与运营建议。

[功能与页面](#功能与页面) · [快速启动](#快速启动) · [Agent 工作流](#agent-工作流) · [测试与评测](#测试与评测) · [可改进的地方](#可改进的地方) · [开发参考](docs/DEVELOPMENT_GUIDE.md)

> 本项目处于持续开发和验收阶段。资讯数量不等于玩家热度，模拟讨论不代表真实玩家需求，运营建议不代表已取得增长效果。真实 LLM 的多轮在线能力仍需独立验收。

## 界面预览

深色背景、荧光绿色强调色，围绕任务执行、证据和报告组织信息。

![Agent 对话工作区](docs/test-evidence/agent-ui-2026-12-07/release/01-workspace-1440.png)

![实际任务状态与执行摘要](docs/test-evidence/agent-ui-2026-12-07/release/02-execution-1440.png)

以上为本地实际页面截图。第二张来自真实 SQLite 资料上的 Rule 任务；缺少真实评论时保持“部分完成”，没有将规则结果标成真实 LLM 输出。

[查看证据中心](docs/test-evidence/agent-ui-2026-12-07/release/03-evidence-1440.png) · [查看工具时间线](docs/test-evidence/agent-ui-2026-12-07/release/07-tool-timeline-1440.png) · [查看空证据状态](docs/test-evidence/agent-ui-2026-12-07/release/08-empty-evidence-1280.png)

## 功能与页面

| 页面 | 当前能力 |
| --- | --- |
| 首页概览 | 读取 SQLite，展示来源构成、入库数量、最近采集时间和来源状态 |
| 热点资讯列表 | 按游戏、来源、日期、关键词筛选，查看原文与真实性标记 |
| Steam 游戏动态 | 展示五款游戏已采集新闻及原始链接 |
| 社区讨论 | 展示明确标记的模拟讨论、话题与情感标签，供联调和演示 |
| 采集管理 | 一键采集全部或单一来源，查看新增、重复、失败数量及采集报告 |
| 热点排行榜 | 关联同一事件资讯，展示可靠性、趋势、一致性、相关性及评分依据 |
| 热点趋势分析 | 使用 Plotly 展示资讯发布数量，按游戏、类别、时间和真实性筛选 |
| 玩家洞察 | 基于真实评论分析主题、需求、痛点、情绪与建议；无评论时提示不足 |
| 增长创意中心 | 提供内容运营、活动运营与用户增长探索方案，附步骤、指标和证据 |
| Agent 对话工作区 | 自然语言任务、规划、动态工具调用、执行时间线、证据卡片和分区报告 |

采集默认覆盖 **CS2、Dota 2、PUBG、Apex Legends、Stardew Valley**。RSS 支持多个独立来源；仓库未配置来源时保留空配置，用户需自行添加有效 RSS / Atom 地址。

工程能力包括 Pydantic 数据校验、SQLAlchemy 事务管理、URL 去重、文本标准化、真实/模拟数据隔离、请求超时与有限重试，以及 OpenAI-compatible 模型服务。

## 快速启动

要求 Python 3.11+。SQLite 随 Python 提供，不需要单独部署数据库服务。

```bash
git clone https://github.com/saytowushili/GameTrend-Agent.git
cd GameTrend-Agent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python -m database.db
python -m streamlit run app.py
```

打开 <http://localhost:8501>。Windows PowerShell 使用 `.venv\Scripts\Activate.ps1` 激活环境，并用 `Copy-Item .env.example .env` 复制模板。已有 `.env` 时请保留，避免覆盖私有配置。

首次运行数据库为空，请先前往“采集管理”获取资讯；仓库不包含个人业务数据库。网络失败会返回明确错误，不会用模拟数据替代真实采集。

### 可选：启用模型

不配置 Key 也可以采集、浏览数据并使用 Agent 的 Rule 路径。要使用真实模型，在本地 `.env` 中配置：

| 环境变量 | 说明 |
| --- | --- |
| `ENABLE_LLM` | 明确设为 `true` 才允许调用 |
| `LLM_PROVIDER` | 模型服务名称标记 |
| `LLM_API_KEY` | 对应供应商的私有密钥，仅保存在本地或环境变量中 |
| `LLM_BASE_URL` | OpenAI-compatible API 地址 |
| `LLM_MODEL` | 供应商实际支持的模型名称 |
| `LLM_TIMEOUT_SECONDS` | 单次请求超时 |
| `LLM_MAX_RETRIES` | 有限重试次数 |

环境变量优先于 `.env`。修改后重启服务，页面中打开模型开关并提交任务才会调用。缺少配置、认证失败、限流、超时、非法 JSON 和证据校验失败都会明确报告；Agent 不以规则内容冒充模型成功。

`.env`、密钥文件、SQLite 数据库、日志和虚拟环境由 `.gitignore` 排除；`.env.example` 只保留空密钥模板。完整配置表见 [开发参考](docs/DEVELOPMENT_GUIDE.md#配置)。

## Agent 工作流

```mermaid
flowchart LR
    A[自然语言任务] --> B[识别游戏、时间和意图]
    B --> C[Rule 或 LLM 决策]
    C --> D[注册工具与参数校验]
    D --> E[只读 SQLite 查询]
    E --> C
    C --> F[最终证据核验]
    F --> G[事实、推断、假设分区报告]
```

| 工具 | 用途 |
| --- | --- |
| `search_game_news` | 查询指定游戏和时间范围内的资讯 |
| `get_hotspots` | 查询已聚合事件与评分依据 |
| `analyze_trends` | 统计已采集资讯的发布时间序列 |
| `get_player_insights` | 查询真实原始社区评论与已有标签 |
| `verify_evidence` | 回查证据 ID、URL、引文及查询统计范围 |

工具经过显式注册和参数校验；相同查询受重复执行控制，调用预算为最终核验保留空间。报告中的原始事实必须有原文支持，推断和运营假设分别标记；统计通过查询范围和基础记录溯源，不随意关联到单篇新闻。

支持 24 小时、7 天和 30 天窗口；目前一次处理一款游戏，多游戏任务要求拆分。示例任务按钮真实填入查询，用户确认提交后才执行。

```text
查询 CS2 最近30天的重要新闻，并列出原始来源。
分析 CS2 最近7天资讯发布趋势，不要解释为玩家热度。
分析 CS2 最近7天真实玩家反馈，没有评论请明确说明。
根据 CS2 最近30天热点生成三个内容运营建议，标明证据与假设。
```

## 数据与能力边界

- **真实与模拟隔离**：模拟社区记录均为 `is_mock=True`，不进入真实玩家需求、情绪或热度结论。
- **新闻不是玩家评论**：Steam 官方接口返回新闻；缺少真实评论时不推断玩家抱怨或共识。
- **信息价值不是玩家热度**：缺乏真实行为/互动时间序列时，显示“暂无真实热度数据”，不生成虚假玩家热度排名。
- **引用不等于事实核查**：原文引句与链接校验只证明溯源，语义推断仍需人工复核。
- **缺失数据诚实显示**：未提供的总耗时、推断置信度和完整创意字段不以占位高分或虚构内容补齐。
- **模型与测试区分**：运行元数据明确区分 Rule / Mock / Real LLM。测试夹具和脚本化 Mock 结果不是实际模型能力成绩。

## 测试与评测

最近完整回归记录：**719 passed**（2026-12-07），包含临时 SQLite、采集器离线响应、Agent、证据边界和 Streamlit 页面测试。该数字是验收快照，不是自动更新的 CI 状态。

```bash
python -B -m pytest -q -p no:cacheprovider --tb=short

# 同一固定集：规则32条适用任务；Mock40条，分别统计
python -B -m tests.agent_evaluation.run --mode rules --output /tmp/agent-eval/rules
python -B -m tests.agent_evaluation.run --mode mock --output /tmp/agent-eval/mock
```

40 条人工定义任务、独立评分器和失败轨迹均保留。优化后规则32/32、Mock40/40符合相应固定预期，包含数据不足、澄清和安全拒绝；不能解释为真实 LLM 任务完成率100%。历史四条在线任务仍存在失败，尚未对优化后版本完成新的在线验收。

[固定评测集](docs/AGENT_EVALUATION_DATASET.md) · [评测对照](docs/AGENT_EVALUATION_COMPARISON.md) · [真实 LLM 验收记录](docs/AGENT_REAL_LLM_ACCEPTANCE_REPORT.md) · [完整测试报告](docs/TEST_REPORT.md)

## 可改进的地方

| 优先级 | 方向 | 当前限制与目标 |
| --- | --- | --- |
| P0 | 真实 LLM 在线验收 | 对优化版本逐条执行受控任务，核对多轮决策、结构稳定性、Token与证据链 |
| P0 | 真实社区数据 | 目前缺少真实玩家评论及互动时间序列，需接入允许使用的数据源并保留原始身份 |
| P1 | 语义与意图泛化 | 规则对复杂组合、否定和跨语言表达仍有限，新增未见人工保留集及人工语义审查 |
| P1 | 跨来源交叉印证 | 配置有效RSS、完善来源可靠性信息，提升事件关联及一致性证据覆盖 |
| P1 | Agent 产品能力 | 明确扩展跨游戏分析、上下文追问、总计时和完整创意输出契约 |
| P2 | 执行与持久化 | 增加阶段事件、可取消后台任务和可追溯报告存档；当前结果主要保留在会话中 |
| P2 | 部署与质量工程 | 建立CI、多Python版本验证、全局任务控制、正式迁移和多用户访问方案 |

这些是后续路线，不代表已实现。[详细改进计划与验收建议](docs/ROADMAP.md)

## 项目结构与文档

```text
GameTrend-Agent/
├── app.py / config.py      # 页面入口与环境配置
├── collectors/             # Steam、RSS、模拟社区
├── database/               # SQLAlchemy 与 SQLite
├── services/               # 采集、融合、热点、洞察与模型服务
├── analyzers/              # 事件、相关性、评分与结构化分析
├── agents/ / tools/        # 单Agent、注册工具与证据执行
├── ui_pages/               # 各业务页面与Agent展示适配
├── tests/                  # 单元/集成测试、固定能力评测
├── docs/                   # 开发参考、验收、路线图与截图
└── data/                   # 本地运行数据，不提交数据库
```

- [开发与接口参考](docs/DEVELOPMENT_GUIDE.md)：完整配置、采集、Python接口与评分说明。
- [Agent 专项优化](docs/AGENT_OPTIMIZATION_REPORT.md)：根因、修复与尚未解决的问题。
- [Agent UI/UX 报告](docs/AGENT_UI_UX_OPTIMIZATION_REPORT.md)：字段依赖、状态映射、实际截图和展示边界。
- [AI 使用说明](AI_USAGE.md)：辅助开发与数据真实性约定。
