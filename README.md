# GameTrend Agent

面向游戏社区的热点监测与 AI 分析系统。计划通过 Steam Web API、RSS 和明确标记的模拟社区数据，生成热点摘要、分类、玩家关注点和增长创意，并通过 Streamlit 展示。

## 当前阶段

已完成项目初始化、Steam/RSS 新闻采集、模拟社区数据生成、统一采集服务、单条/批量大模型分析，以及第一版 Streamlit + Plotly 可视化工作台。

第二阶段新增独立的多源数据融合服务，支持只读查询、清洗、重复识别与跨来源事件关联候选；现有采集器、数据库结构和页面调用方式保留。

第二阶段热点分析接口已提供十类规则识别、可选 LLM 语义补充、可配置的价值评分，以及 24 小时/7 天/30 天窗口。没有真实互动时间序列时明确标注“热度证据不足”，不输出真实玩家热度结论。

Steam、RSS、模拟社区数据模块已通过统一采集服务接入，Streamlit 页面可读取 SQLite、筛选资讯并点击按钮执行采集；LLM 分析器提供独立 Python 接口，当前页面不会自动调用模型。初始化与 pytest 不联网；真实采集失败不会以模拟数据替代。LLM 默认关闭，无 Key 时明确返回演示模板。

## 技术栈

Python 3.11+、Streamlit、Pandas、Plotly、Requests、Feedparser、SQLAlchemy、SQLite、Pydantic 2、OpenAI SDK（兼容 OpenAI API 格式）。SQLite 使用 Python 标准库驱动，无需独立数据库服务。

## 目录结构

当前目录就是项目根目录，不需要再创建同名子目录。

```text
GameTrend-Agent/
├── app.py
├── config.py
├── config/
│   └── rss_sources.yaml
├── requirements.txt
├── .env.example
├── .gitignore
├── .streamlit/
│   └── config.toml
├── README.md
├── AI_USAGE.md
├── data/
│   └── .gitkeep
├── collectors/
│   ├── __init__.py
│   ├── steam_collector.py
│   ├── rss_collector.py
│   └── mock_collector.py
├── database/
│   ├── __init__.py
│   ├── models.py
│   └── db.py
├── services/
│   ├── __init__.py
│   ├── dashboard_service.py
│   ├── data_fusion_service.py
│   ├── hotspot_service.py
│   └── ingestion_service.py
├── analyzers/
│   ├── __init__.py
│   ├── hotspot_analyzer.py
│   └── llm_analyzer.py
├── utils/
│   ├── __init__.py
│   └── normalizer.py
└── tests/
    ├── __init__.py
    ├── test_collectors.py
    ├── test_database.py
    ├── test_dashboard.py
    ├── test_data_fusion_service.py
    ├── test_hotspot_analyzer.py
    ├── test_hotspot_service.py
    ├── test_ingestion_service.py
    ├── test_llm_analyzer.py
    ├── test_mock_collector.py
    ├── test_rss_collector.py
    ├── test_steam_collector.py
    └── test_steam_ingestion.py
```

`data/gametrend.db` 将在初始化后生成，数据库及其临时文件不纳入版本管理。

## 安装与启动

在项目根目录执行（macOS / Linux）：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python -m database.db
python -m streamlit run app.py
```

已有虚拟环境时，跳过创建步骤；已有 `.env` 时保留现有配置，不要用示例覆盖。Windows PowerShell 使用 `python -m venv .venv`、`.venv\Scripts\Activate.ps1` 和 `Copy-Item .env.example .env`。

浏览器访问 <http://localhost:8501>。页面启动时也会自动初始化数据库，重复初始化不会删除已有数据。停止服务使用 `Ctrl+C`。

## 可视化工作台

项目名称：**GameTrend Agent——游戏热点监测与 AI 分析系统**。使用 Streamlit + Plotly，深色界面、荧光绿强调色和醒目的模拟数据标记；支持桌面和窄屏访问。

```bash
source .venv/bin/activate
streamlit run app.py
```

访问 `http://127.0.0.1:8501`。默认只监听本机，关闭服务使用启动终端中的 `Ctrl+C`。若修改 Python 模块或环境配置后未生效，请重启服务。

左侧导航包含五个部分：

| 页面 | 功能 |
| --- | --- |
| 首页概览 | SQLite 实时记录总量、Steam/RSS/模拟社区数量、最近采集时间、来源状态；Plotly 来源分布与各游戏入库数量图 |
| 热点资讯列表 | 标题、游戏、来源、发布时间、类型、模拟标记和原始链接；游戏/来源/日期/关键词筛选，真实/模拟范围，分页及正文预览 |
| Steam 游戏动态 | 五款游戏的最新入库新闻，开发者公告识别开关、正文摘录和可点击的原始链接 |
| 社区讨论 | 醒目标注的模拟讨论、话题、情感、模拟时间和互动数；支持游戏/话题/情感筛选 |
| 采集管理 | 全部、Steam、RSS、模拟社区四种采集按钮；可调条数和种子，查看每来源的新增/重复/失败及下载脱敏报告 |

页面每次运行都读取 SQLite，不使用静态演示指标。按钮调用统一采集服务，执行期间禁用当前会话中的重复点击，完成后重新读取数据库并刷新页面；当前会话的任务结果与保存的 JSON 报告都可用于显示最新状态。也可以点击侧栏“刷新数据”查看命令行等外部方式写入的数据。

时间统一显示为上海时区（UTC+8）。最近采集时间优先取当前数据库对应任务的结束时间；旧数据没有任务报告时，取真实新闻的 `collected_at` 并注明来源，模拟记录的固定生成时间不作为实际采集时间。来源状态表示已有数据或最近任务结果，不冒充实时远端健康探测；独立测试数据库的报告不会混入业务库。

当前项目真实新闻仅来自 Steam 与 RSS，页面按现有采集器来源约定区分：真实 `news` 中 `source_name="Steam"` 为 Steam，其他真实新闻为 RSS；模拟社区要求 `is_mock=True` 且 `source_type="community"`。图表展示记录构成，不代表玩家讨论量或真实热度。Steam 新闻流可能含第三方资讯，只有可从来源链接识别的条目才标记为开发者公告。

空库、无匹配结果、RSS 空配置、采集失败和数据库异常均有可读提示。页面不提供 Key 输入框或完整配置输出；显示文本、来源链接和下载报告会检查敏感值，原始异常不会直接显示。分析 API 不会因访问页面而自动调用。

第一阶段验收覆盖五个页面、原文链接、筛选、四个按钮服务调用、空库、失败提示和凭据脱敏，当时最终 280 项 pytest 测试通过。完整结论及真实 LLM HTTP 401 问题见 [第一阶段验收报告](docs/TEST_REPORT.md)。第二阶段融合服务的最新用例数量以当前 `pytest` 输出为准。

## 配置

配置由 `config.py` 的 Pydantic `Settings` 校验；系统环境变量优先于项目根目录的 `.env`。配置在进程内缓存，修改后重启应用。

| 环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| `APP_NAME` | `GameTrend Agent` | 应用配置名称 |
| `LOG_LEVEL` | `INFO` | DEBUG / INFO / WARNING / ERROR / CRITICAL |
| `DATABASE_PATH` | `data/gametrend.db` | SQLite 文件路径；相对路径以项目根目录为基准 |
| `HTTP_TIMEOUT_SECONDS` | `15` | HTTP 读取超时，必须大于 0 |
| `STEAM_CONNECT_TIMEOUT_SECONDS` | `5` | Steam HTTP 连接超时，必须大于 0 |
| `STEAM_MAX_RETRIES` | `2` | 首次请求失败后的最大重试次数，范围 0–5 |
| `STEAM_RETRY_BACKOFF_SECONDS` | `0.5` | 指数退避基数，范围 0–10 秒；每次等待最多 30 秒 |
| `RSS_SOURCES_PATH` | `config/rss_sources.yaml` | RSS 来源配置路径；相对路径以项目根目录为基准 |
| `RSS_CONNECT_TIMEOUT_SECONDS` | `5` | RSS HTTP 连接超时，必须大于 0 |
| `RSS_MAX_ITEMS_PER_SOURCE` | `20` | 每个 RSS 来源最多处理的条目数，范围 1–100 |
| `STEAM_API_KEY` | 空 | 后续 Steam 接口配置，当前可留空 |
| `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `OPENAI_MODEL` | 见示例 | 兼容保留的旧配置；新分析器使用下列 `LLM_*` 变量，不自动回退到旧 Key |
| `LLM_PROVIDER` | `openai-compatible` | 服务名称标记，实际请求地址由 `LLM_BASE_URL` 决定 |
| `LLM_API_KEY` | 空 | 模型 API Key，使用 SecretStr 管理；缺失时返回演示模式 |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | OpenAI 格式兼容服务地址 |
| `LLM_MODEL` | 空 | 服务端实际支持的模型名称，真实调用时必填 |
| `ENABLE_LLM` | `false` | 明确设置为 true 才允许真实模型调用 |
| `LLM_TIMEOUT_SECONDS` | `45` | SDK 单次请求超时，范围大于 0 且不超过 180 秒 |
| `LLM_MAX_RETRIES` | `1` | SDK 最大重试次数，范围 0–3 |

密钥使用环境变量和 `SecretStr` 管理，不要写进代码、日志或提交到 Git。`.env` 已被忽略。日志输出到终端；数据库事务异常会回滚并记录日志。

## 数据约定

- `utils.normalizer.ContentItem` 是未来采集器和服务之间统一的 Pydantic 数据模型；SQLAlchemy ORM 仅负责存储。
- 字段包含 `source_name`、`external_id`、`source_url`、`title`、`content`、`game_name`、`app_id`、`source_type`、`like_count`、`comment_count`、`topic_category`、`sentiment`、`published_at`、`collected_at` 和 `is_mock`。
- 真实数据必须携带非空 `source_name` 和 HTTP(S) `source_url`，默认 `is_mock=False`。
- 模拟数据必须显式传入 `is_mock=True`，可以没有真实链接；不得将模拟内容冒充真实来源。
- `source_type` 区分 `news` 与 `community`；`is_mock` 独立标记真实性。Steam/RSS 默认是 `news`，模拟讨论是 `community`。新闻未提供的互动数保持 `None`，不假填为 0，也不生成模拟互动数。
- 时间戳必须包含时区，SQLite 读写统一转换为 UTC。
- 表 `content_items` 额外包含自增 `id`；`source_name + external_id` 和非空 `source_url` 分别唯一，避免重复入库。多个无链接的模拟记录仍可共存。数据库约束也会拒绝缺少来源链接的真实记录。
- 所有网络调用必须设置超时，处理异常并记录日志。
- 采集模块与分析模块不得依赖 Streamlit；前端通过服务层接入后续业务功能。

## Steam 新闻采集

使用 Steam 官方 `ISteamNews/GetNewsForApp/v2/` 公共接口，不需要 API Key。默认依次采集 CS2（730）、Dota 2（570）、PUBG（578080）、Apex Legends（1172470）、Stardew Valley（413150），每款请求最近 10 条新闻。实际返回可能不足 10 条。

```bash
# 仅 Steam，五款游戏，采集并写入配置的 SQLite
python -m services.ingestion_service --source steam

# 只采集 CS2；--app-id 可重复指定
python -m services.ingestion_service --source steam --app-id 730 --count 10
```

也可以只采集而不入库：

```python
from collectors.steam_collector import fetch_steam_news
from services.ingestion_service import save_news_items

result = fetch_steam_news(730, count=10)
print(result.success_count, result.failed_count, result.duplicate_count)
if result.errors:
    print(result.errors)
if result.items:
    print(result.items[0].model_dump(mode="json"))
    storage = save_news_items(result.items)
    print(storage.model_dump())
```

`fetch_steam_news(app_id, count=10, *, maxlength=0)` 返回 Pydantic `SteamFetchResult`；`items` 为 `ContentItem` 列表。`maxlength=0` 获取完整正文，正文保留接口原文，可能包含 HTML/BBCode；命令行样例仅预览正文前 300 字符。新闻发布时间由 Unix 秒转换为 UTC。`external_id` 为 `AppID:gid`，`source_name="Steam"`，`is_mock=False`。

连接失败、连接/读取超时、HTTP 429/500/502/503/504 支持指数退避重试；默认总计最多尝试 3 次。其他 HTTP 错误、非法 JSON、响应 AppID 不匹配等返回可读错误，单款游戏失败不阻塞后续游戏。单条新闻校验失败会跳过并记录原因。

统计口径：`received_count` 为收到的新闻数；`success_count` 为校验通过并按 URL 去重后的新闻数；`failed_count` 为无效新闻数；`duplicate_count` 为本次响应中重复 URL 的条数；`request_failed` 单独标识整个请求或响应失败。请求失败时，不把未知新闻数记成 10 条失败。入库统计单独记录新增、重复和失败数。所有这些数量均为**新闻条数，不是玩家讨论量或活跃人数**。

采集响应内部和 SQLite 跨次入库均按 `source_url` 去重；数据库唯一索引也防止并发重复写入。入库同时保留原有来源 ID 唯一约束，冲突时保留已有记录，不覆盖正文。

## RSS / Atom 配置与采集

默认 `config/rss_sources.yaml` 保留为空：

```yaml
sources: []
```

没有配置订阅源时，命令行输出添加来源的提示，不访问网络、不写入数据库。此目录不包含 `__init__.py`，避免与根目录的 `config.py` 配置模块冲突。

添加来源前，先从发布者官网确认其公开的 RSS/Atom 链接，并验证实际返回订阅 XML。不要把新闻首页等普通网页当作 RSS URL。下面的地址已在 2026-12-06 从 Stardew Valley 官网公开的 RSS 链接发现，并通过真实下载和解析验证；仅作为可选示例，未自动写入默认配置：

```yaml
sources:
  - name: "Stardew Valley 官方网站"
    url: "https://www.stardewvalley.net/feed/"
    enabled: true
    category: "official_game_news"
```

支持多个来源。每项包含 `name`、`url`、`enabled`、`category`；`enabled: false` 的来源不发起请求。`category` 作为来源元数据保留在采集结果中。无效配置项会记录错误，其余有效来源继续采集；文件格式错误则返回可读错误。重复来源名称或订阅 URL 会被报告并跳过。

```bash
# 采集并输出各来源的统计，不写入数据库
python -m collectors.rss_collector

# 显式指定配置和每来源条数上限
python -m collectors.rss_collector --config config/rss_sources.yaml --limit 10

# 采集后复用现有入库服务写入 SQLite
python -m collectors.rss_collector --save
```

```python
from collectors.rss_collector import collect_rss_sources, load_rss_sources
from services.ingestion_service import save_news_items

config = load_rss_sources()
print(config.sources, config.errors)
batch = collect_rss_sources(max_items=10)
for result in batch.results:
    print(result.source.name, result.success_count, result.errors, result.warnings)
    if result.items:
        print(result.items[0].model_dump(mode="json"))
        print(save_news_items(result.items).model_dump())
```

实现约定：

- `requests` 分别设置连接和读取超时，流式下载最多 5 MiB；`feedparser` 只解析下载后的字节，不直接联网。
- 每来源默认处理订阅中前 20 条，硬上限 100 条，保留原始订阅顺序；不声称订阅一定按时间排序。`received_count` 是源中总条数，`processed_count` 是上限内处理条数，`limited_count` 是未处理条数。
- 支持 RSS 和 Atom。普通 HTML、无效 XML 和无法识别的订阅格式会报错，单个来源的网络或解析失败不阻塞其他来源。
- 标题、摘要、原始文章链接和真实发布时间统一为 `ContentItem`；`source_name` 来自配置，`source_url` 为文章链接，`is_mock=False`。`content` 保存摘要，可能包含经过 feedparser 清理的 HTML，不代表抓取了文章全文。
- 缺少摘要时使用空字符串。缺少可解析发布时间或有效 HTTP(S) 原始链接时跳过并记录警告；不使用当前时间、更新时间、GUID 或订阅首页来伪造缺失值。相对文章链接根据实际下载地址解析。
- 缺少有效标题等其他校验错误计入 `failed_count`；缺日期/链接计入 `skipped_count`。成功条目在单来源内、同一批次跨来源均按 `source_url` 去重；重复条目计入 `duplicate_count`。跨批次入库复用 SQLite 的 URL 唯一索引。
- RSS 条数表示订阅内容数量，不代表玩家讨论量。`parse_rss_feed` 可单独解析 XML，`fetch_rss_news` 采集单来源，`collect_rss_sources` 按配置采集全部来源，均返回 Pydantic 结果。

真实 RSS 验证记录保存在本地 `data/rss_verification.json`：收到 10 条、按验证上限解析 3 条，临时 SQLite 新增 3 条、重复写入跳过 3 条。默认配置保持为空，验证没有向正式数据库写入 RSS 记录。

## 模拟社区数据

`collectors/mock_collector.py` 默认生成 80 条社区模拟讨论，支持 50–100 条。覆盖 CS2、Dota 2、PUBG、Apex Legends、Stardew Valley，以及版本更新、角色讨论、游戏活动、平衡性、游戏攻略、匹配体验、玩家建议、游戏赛事八类话题。默认每款游戏 16 条、每类话题 10 条；每款游戏均包含全部八类话题。

```bash
# 生成、写入 SQLite，并打印 10 条带模拟标记的样例
python -m collectors.mock_collector --count 80 --seed 42

# 同一批次增加到 100 条时，已有前 80 条保留并去重，新增后续条目
python -m collectors.mock_collector --count 100 --seed 42
```

也可以只生成，不写入数据库：

```python
from collectors.mock_collector import generate_mock_discussions
from services.ingestion_service import save_content_items, load_analysis_items

items = generate_mock_discussions(count=80, seed=42)
print(items[0].model_dump(mode="json"))
storage = save_content_items(items)

# 真实热点分析的读取入口，默认在 SQL 中排除全部模拟数据
real_items = load_analysis_items()

# 仅用于标注了“模拟数据”的界面演示与算法联调
demo_items = load_analysis_items(include_mock=True)
```

每条记录都包含游戏名称和 AppID、评论正文 `content`、模拟时间 `published_at`、模拟点赞数 `like_count`、模拟评论数 `comment_count`、话题 `topic_category`、情感 `sentiment`，并固定 `source_type="community"`、`is_mock=True`、`source_name="模拟社区（合成数据）"`、`source_url=None`。标题和正文还带有可见的模拟标识。

情感标签为 `positive`（正向）、`neutral`（中性）、`negative`（负向），是生成模板的标签，不是对真实玩家文本的分析结果。点赞数范围为 0–1500，评论数范围为 0–200，都是合成随机值，不代表真实社区分布。

复现约定：使用局部 `random.Random(seed)`，不修改全局随机状态。默认种子为 42，固定时间基准为 **2026-12-01 12:00:00 UTC**；模拟发布时间分布在该基准之前七天，`collected_at` 也固定为该基准，保证完整数据模型逐字段可复现。需要调整模拟日期时，显式传入带时区的 `reference_time`，或使用 `--reference-time`，不要依赖运行当天的时间。

每个游戏/话题组合在重复出现时轮换不同的情感文本，结合对应游戏的讨论对象形成差异化评论，不靠编号伪造内容差异。稳定的 `mock-community:v1:` 外部 ID 按种子、时间基准和条目位置生成；重复入库不会增加同一批数据，数量增加会保留已有前缀。生成规则未来发生实质变化时应升级版本前缀。游戏活动、版本改动和赛事描述均为假设场景；Stardew Valley 使用联机农场与虚构民间比赛语境。

**这些记录只用于展示、测试和算法联调。模拟点赞数、评论数、类别占比、情感占比及时间分布不能支持真实热点趋势结论。** 业务分析应从默认的 `load_analysis_items()` 读取；演示模式需要明确启用并持续展示模拟标识。当前 LLM 只做单条新闻推断，尚未实现真实社区热点趋势统计。

## 统一数据采集服务

`services/ingestion_service.py` 提供四个统一入口，均返回 Pydantic `CollectionReport`：

```python
from services.ingestion_service import (
    run_all_collectors, run_steam_collector, run_rss_collector, run_mock_collector,
)

# 默认五款游戏各 10 条 Steam 新闻、配置内启用的 RSS、80 条模拟讨论
report = run_all_collectors(report_path="data/ingestion_report.json")
print(report.status, report.real_data, report.mock_data)

# 也可以单独运行；engine 参数用于指定 SQLAlchemy 测试数据库
steam_report = run_steam_collector(app_ids=[730], count=10)
rss_report = run_rss_collector(config_path="config/rss_sources.yaml", max_items=10)
mock_report = run_mock_collector(count=80, seed=42)
```

以上函数默认写入 `DATABASE_PATH` 指定的业务数据库。`report_path` 可选，指定后原子写入 JSON 报告；未指定时只返回报告对象。已有 `save_news_items`、`save_content_items`、`collect_and_store_steam_news` 接口保留兼容。

命令行默认执行全部数据源：

```bash
# 一键执行并保存报告
python -m services.ingestion_service --report data/ingestion_report.json

# 单独执行其中一种
python -m services.ingestion_service --source steam --app-id 730 --count 10
python -m services.ingestion_service --source rss --rss-config config/rss_sources.yaml --rss-limit 10
python -m services.ingestion_service --source mock --mock-count 80 --mock-seed 42
```

命令行未指定 `--report` 时，报告按任务 ID 保存到 `data/reports/ingestion_<任务ID>.json`，并打印到终端。返回状态为 `success`、`partial_failure`、`failed` 或 `skipped`；部分失败、全部失败和报告保存失败均以非零退出码结束。RSS 空配置或停用来源明确报告为跳过，不冒充采集成功。

统一处理流程：

1. 每个 Steam 游戏、RSS 来源、模拟生成任务分别执行，记录 UTC 开始/结束时间、状态、错误和警告；单个来源失败不阻止其余来源。
2. 全部内容重新通过 `ContentItem` 校验，清理标题/正文的 HTML、常见 BBCode、控制字符和多余空白，Unicode 规范化，时间统一为 UTC。保留来源信息、真实/模拟标记与未知互动数的空值。
3. URL 使用 Pydantic 规范化后的完整 HTTP(S) 地址去重，保留查询参数和片段。单批内部先去重，跨来源/跨任务由 SQLite URL 唯一索引和来源 ID 唯一约束去重。无 URL 的模拟社区数据使用稳定的来源名称与外部 ID。
4. 逐条提交 SQLite；单条写入异常回滚该条，其余继续。重复记录保留已有版本。写入失败不会污染跨来源的内存去重状态，其他来源仍可再次尝试保存同一链接。
5. 报告按 `is_mock` 分为 `real_data` 与 `mock_data`，并提供每个来源的明细。来源返回的真实性标记不匹配时拒绝入库，不通过修改标记掩盖异常。

主要报告字段：

| 字段 | 含义 |
| --- | --- |
| `task_id` / `collector` | 本次任务 ID 与执行范围 |
| `started_at` / `finished_at` / `duration_seconds` | 任务开始、结束与耗时；每个来源也有开始/结束时间 |
| `database_path` / `report_path` | 目标数据库与成功保存的报告路径 |
| `received_count` | 接口实际返回或生成的原始记录数 |
| `collected_count` | 采集器交给统一服务的候选记录数 |
| `normalized_count` | 统一清洗校验并完成批内去重后的记录数 |
| `inserted_count` / `duplicate_count` | 新增入库与各阶段重复跳过数 |
| `skipped_count` / `limited_count` | 缺失必要信息而跳过的记录数、超过采集上限而未处理的记录数 |
| `validation_failed_count` / `write_failed_count` | 无效记录数与数据库写入失败记录数 |
| `failed_count` | 上述两类失败记录数之和 |
| `source_failure_count` | 请求、配置或执行失败的来源数，独立于失败记录数 |

各阶段数量用于不同处理环节，不能重复相加。接口不可用时，不知道有多少新闻可采集，因此该来源记录数保持为 0，并单独记录来源失败及原因，不把请求的 10 条新闻都算作失败。新闻数量与采集报告的任务统计均不代表玩家讨论量；模拟互动数禁止用于真实热点趋势结论。

2026-12-06 的真实端到端验收报告保存于本地 `data/ingestion_report.json`，核对记录为 `data/ingestion_e2e_verification.json`。验收使用报告中注明的独立 SQLite 文件：首次写入 50 条真实 Steam 新闻和 80 条模拟讨论，RSS 空配置跳过；随后重复采集 CS2 跳过 10 条、重复生成模拟数据跳过 80 条。默认真实分析读取 50 条新闻，原有业务数据库校验值未改变。

## 多源数据处理与融合（第二阶段）

`services/data_fusion_service.py` 复用 `ContentItem`，不调用外部接口或模型，不建表、不写入/删除原始数据，不替换既有入库或 Dashboard 服务。接口返回 Pydantic `FusionResult`，区分完整记录、去重视图和待核查关联。

```python
from services.data_fusion_service import FusionQuery, fuse_content_items, query_fused_data

# 默认只查真实数据；游戏名称与来源名称使用数据库中的精确值
result = query_fused_data(FusionQuery(
    game_name="CS2",
    source_names=["Steam"],
    published_from="2026-12-01T00:00:00+08:00",
    published_to="2026-12-07T00:00:00+08:00",
    limit=500,
))
print(result.status, result.matched_count, result.truncated)
for item in result.real_items:
    print(item.title, item.source_name, item.source_url, item.is_mock)

# 显式包含模拟数据，用于带标记的展示；也可使用 data_scope="mock"
demo = query_fused_data({"data_scope": "all", "source_type": "community"})
assert all(item.is_mock for item in demo.mock_items)

# 也可以处理采集器返回的 ContentItem 列表，不必先写库
# batch = fuse_content_items(steam_result.items + rss_result.items + mock_items)
```

查询选项：`game_name`、`source_names`（多个来源取并集）、`source_type`（`news`/`community`）、`data_scope`（默认 `real`，或 `mock`/`all`）、`published_from`/`published_to` 和 `limit`。时间上下界均包含端点，必须带时区；按发布时间倒序、同一时间按数据库 ID 升序返回。时间在 UTC 清洗后精确筛选，兼容现有 SQLite 中不同小数精度的时间文本。`engine` 参数可注入测试数据库。

字段与缺失值规则：

- 标题、正文清理 HTML/BBCode、控制字符与多余空白，统一 Unicode 和 UTC 时间；`content=None` 转为空字符串，空白游戏名称保留为 `None`，不凭标题猜游戏。
- 保留 `source_type`、`source_name`、完整 `source_url`、游戏、来源 ID、时间及 `is_mock`；不生成虚假来源、缺失发布时间或互动数。原始字典必须显式带布尔 `is_mock`、`published_at` 和 `collected_at`，缺少或无时区时报告无效记录，不用当前时间补齐。
- 真实记录必须有有效来源名称和 URL；模拟社区不允许宣称真实来源 URL。两类数据不会互相去重或关联。无效记录有日志与 `issues`，其他有效记录继续处理；参数和数据库异常也返回可读错误并记录日志，不回显原始异常或凭据。

重复与关联规则：

1. **完整 URL 优先：** 保留查询参数和片段；同为真实或同为模拟、内容类型相同且游戏/AppID 无冲突的同 URL 记录，在 `items` 视图只保留首条。`records` 仍保存全部清洗后记录及每条来源，原始数据库不变。重复证据保存在 `duplicates`，`decision="duplicate"`。
2. **无 URL 辅助识别：** 仅比较同来源、同类型、同真实性、同已知游戏、24 小时内的记录。规范化标题相同、至少 80 个规范化正文字符、数字/版本锚点一致且正文相似度至少 0.97 时，产生 `decision="candidate"`。这类候选仍保留在 `items`，避免把不同玩家相似发言或重复模板当作确定重复。
3. **跨来源事件关联：** 来源名称不同、真实性相同、游戏已知且一致、AppID 无冲突、48 小时内，标题相似度至少 0.8、正文至少 80 字符且相似度至少 0.85、数字锚点一致，才返回 `event_links`。新闻可与真实社区内容形成候选，但不改变其类型或数量。仅标题相似、空正文、不同版本号或未知游戏不会产生候选。
4. 所有事件关系均为成对的 `candidate`，附带规则证据与分数，**不等同于确认同一事件**，不进行传递合并。相似度使用规范化文本的 `SequenceMatcher`；超过 8000 字符的正文只允许完全相同的文本匹配，避免截断比较掩盖后半部分差异。

`records[*].index` 是本次结果内的引用索引，重复与事件候选通过它引用记录；数据库查询另提供 `database_id`。`items` 为确定 URL 去重视图，`real_items`/`mock_items` 分开返回。`matched_count` 为筛选后有效原始记录数，`truncated` 指明条数上限是否截断；`limit` 默认 500、最大 2000，在关联计算前截断，关联只涵盖本次返回窗口。无 URL 候选与已确认重复分别检查 `decision`，不能把 `duplicates` 列表长度直接当作去重数量。

**记录条数、候选关联数和模拟互动数均不是独立玩家讨论量。** 关联只表示内容证据接近，不证明玩家活跃度、事件真实性或来源之间相互独立。当前实现适用于第一版小规模 SQLite；来源/游戏在 SQL 筛选，时间精确筛选与排序在内存进行，后续数据量增大时再优化，不在当前阶段改造存储。

针对性测试（2026-12-06）：35 项通过；整个项目 pytest：315 项通过。

```bash
python -m pytest -q tests/test_data_fusion_service.py
```

测试使用临时 SQLite 覆盖 Steam/RSS/社区统一查询、URL 去重视图、无 URL 候选、标记保留、事件反例、时间精度、空库、数据库异常与日志。若本地存在 `data/gametrend.db`，另从其只读快照验证真实现存数据，不往业务库写测试夹具；没有本地库时仅跳过该快照用例。本次验收实际库查询得到 50 条真实 Steam 新闻和 80 条模拟社区内容，按默认范围、显式模拟范围、游戏与发布时间筛选均成功，业务库 SHA-256 前后不变。当前库没有 RSS 记录，所以 RSS 多来源路径以明确标注的合成测试夹具验证，不宣称取得了新的真实 RSS 数据。

## 热点识别与价值评分（第二阶段任务二）

`analyzers/hotspot_analyzer.py` 提供主题识别与评分，`services/hotspot_service.py` 从融合服务只读查询 SQLite 并生成 Pydantic 热点报告。默认规则分类、真实数据范围，不自动联网、调用付费模型或改写数据，也尚未新增 Dashboard 页面。

```python
from services.hotspot_service import analyze_hotspots, analyze_24h, analyze_7d, analyze_30d

report = analyze_hotspots({"window": "7d", "game_name": "CS2"})
print(report.status, report.notices)
for hotspot in report.real_hotspots:
    print(hotspot.hotspot_title, hotspot.topic_category, hotspot.total_score)
    print(hotspot.trend_score, hotspot.trend_evidence)  # 无互动轨迹时为 None，并解释证据不足
    print(hotspot.score_evidence.model_dump())

# 固定评估时点以复现测试；现有记录的 collected_at 晚于该时点时不会被使用
daily = analyze_24h(as_of="2026-12-06T13:30:00Z")
weekly = analyze_7d(as_of="2026-12-06T13:30:00Z")
monthly = analyze_30d(as_of="2026-12-06T13:30:00Z")

# 显式演示：real_hotspots 与 mock_hotspots 分开返回、分开排序
demo = analyze_7d(data_scope="all")
```

识别类别为：版本更新、新游戏发布、游戏活动、角色或装备调整、游戏平衡性、玩家反馈、游戏赛事、游戏攻略、游戏运营活动、其他。中英文关键词基于清洗后的标题/正文匹配；英文使用单词边界。每个关键词只计一次，标题命中 2 分、仅正文命中 1 分；取最高类别，同分按类别字符串确定次序。没有命中则归“其他”。分类置信值仅是规则启发值，不是校准概率。

显式设置 `analyze_hotspots(..., use_llm_classification=True)` 才允许补充语义，最多处理 20 条真实记录，复用现有 LLM 的超时、输出校验与证据约束。模拟输入、演示输出和调用失败不影响规则结果；不同类别有分歧时保留规则并降低分类置信值。旧 LLM 类别通过映射转换到新类别，“新游戏发布”“游戏运营活动”当前主要依赖新规则。不会用模型推测的相关性分或新编链接替换当前证据。

### 评分配置与计算依据

在 `.env` 或系统环境变量中配置：

```dotenv
HOTSPOT_WEIGHT_ALPHA=0.30
HOTSPOT_WEIGHT_BETA=0.25
HOTSPOT_WEIGHT_GAMMA=0.25
HOTSPOT_WEIGHT_DELTA=0.20
HOTSPOT_SOURCE_RELIABILITY={}
```

四个权重各为 0–1 且和必须为 1；默认只是初始政策参数，未经业务效果校准。来源分是来源名到 0–100 严格整数的 JSON 对象；默认空对象。可以在独立评审后设置 `{"Steam":80}` 等人为先验，但这**不是本项目对 Steam 的事实评级**，也不意味着其新闻流都是开发者官方公告。修改环境配置后重启应用。

`S=αR+βT+γC+δG`，所有已知分项与总分均在 0–100，未知分项为 `null`，按 0 贡献，**不重分配剩余权重**：

| 指标 | 明确的计算方式 | 缺失/局限 |
| --- | --- | --- |
| R 来源可靠性 | 已配置来源分之和 ÷ 本热点全部去重来源名称数 | 全部未配置为 `null`；部分未知按 0 贡献并标记缺失，不因名称含 Steam 就给高分 |
| T 互动变化 | 窗口内同一输入记录至少三个同口径互动快照，按时间排序，取首/中间索引/末观察点；计算前后段单位秒新增互动速率 `v1/v2`，`T=100×v2/(v1+v2)` | 每条关联记录均须覆盖至少半个窗口，时间不早于发布，累计数不可回退；缺失、重复观测时间、前后无变化均为 `null`。50 只表示速率持平 |
| C 跨来源覆盖 | 对融合规则候选事件计算 `C=100×(n−1)/n`；单来源为 0 | 同来源名、保守域名后缀相同或长正文完全相同的转载只算一个单元；这是候选覆盖代理量，未证明来源独立或事实为真 |
| G 社区相关性 | 已知游戏 +40；非“其他”主题且分类置信值≥0.5 +40；AppID 或正文/标题的明确游戏名称 +20 | 不是玩家关注度调查；缺少相应条件不加分，不能因未知字段给满分 |

`InteractionSnapshot` 是可选的调用方输入，要求来源、外部 ID、URL、观察时间、真实性和非负计数均可追溯；现有数据库没有这种轨迹，**不会把 `ContentItem` 上的单次点赞/评论数复制成快照**。指标只使用三次观察均存在的同一组计数；快照必须匹配输入来源 ID、URL 和真实性。模拟快照最多用于单独演示，绝不计入真实热度证据。

C 使用末两段域名作保守归并，可能将同一公共后缀下的不同站点过度归并，且无法验证所有跨站转载关系；它宁可少计覆盖，也不声称独立事实核查。事件分组要求组内每一对记录均有融合关联证据，禁止 A–B、B–C 就推定 A–C。`event_link_status` 始终说明单条线索或跨来源候选。

每个热点含需求中的 ID、标题、游戏、类别、关联记录、来源数、首次/末次观测时间、四分项、总分、证据链接、模拟标志和置信度，并附 `score_evidence`、`trend_evidence`。`first_seen_at`/`last_seen_at` 是当前关联记录的最早/最晚采集时间，不是事件真正发生时间；不改写为本次算法执行时间。ID 由成员身份生成，同一成员集合跨窗口一致，成员变化时可能改变。

默认按价值分排序，同分按 ID 稳定排序，真实与模拟分别排列。`confidence` 当前最多为 medium：缺少真实互动轨迹或来源配置时为 low；有真实轨迹、来源配置时可为 medium，不能把规则分数当成经独立核实的高置信结论。`heat_evidence_sufficient` 只表示具备计算互动变化所需的输入，不表示代表整个游戏社区。

### 时间窗口与证据不足

查询 `24h`、`7d`、`30d` 时，同时读取相邻的前一等长窗口，分别输出真实/模拟、各主题的 `publication_windows` 计数和差值。当前窗包含左端点，前窗不包含与当前窗重合的右端点；未来发布或评估时点后才采集的记录不参与。**发布数变化不能称为真实热度变化**；当前库只是定量抓取快照，并非历史媒体报道的完整样本。

缺少互动轨迹时 `trend_score=None`、`heat_evidence_sufficient=False`、置信度 low；仍可查看资讯价值线索和明确的缺失项，不能发布“真实玩家热度排行榜”。默认输入上限 500、最大 2000，截断会在报告明确提示计数不完整。

例：实际库某条已识别主题且游戏信息明确的单来源新闻，在未配置来源分、无互动轨迹时 `R=null,T=null,C=0,G=100`，默认 `S=20`；这是带缺失项的政策评分，不是 20 点玩家热度。详细实测示例与回归结果见 [热点任务开发与测试报告](docs/HOTSPOT_REPORT.md)。

## 大模型新闻分析

`analyzers/llm_analyzer.py` 提供单条 `analyze_game_news(news_item)` 和批量 `analyze_game_news_batch(news_items)`。输入可为项目 `ContentItem`、完整的序列化记录，或包含 `title`、`content`、`game_name`、`source_name`、`source_url` 的字典。真实输入必须有原始 HTTP(S) 链接；未知游戏保持 `None`，不猜测关联游戏。模拟输入必须保留 `is_mock=True`。

配置在 `.env` 或系统环境中设置，示例默认安全关闭：

```dotenv
LLM_PROVIDER=openai-compatible
LLM_API_KEY=
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=
ENABLE_LLM=false
LLM_TIMEOUT_SECONDS=45
LLM_MAX_RETRIES=1
```

要实际调用模型，设置 `ENABLE_LLM=true`、填写自己的 `LLM_API_KEY`，并将 `LLM_MODEL` 改为服务端支持的模型名称。兼容服务还需要设置对应 `LLM_BASE_URL`。分析器使用 Chat Completions、JSON object 模式和 `max_tokens`；服务或模型不支持这些参数时会返回明确的 API 错误，不静默改为未校验文本。修改配置后重启进程。

```python
from analyzers.llm_analyzer import analyze_game_news, analyze_game_news_batch
from services.ingestion_service import load_analysis_items

# 默认读取真实输入；未启用 LLM 或未配置 Key 时，结果仍明确标为演示。
items = load_analysis_items()
if items:
    result = analyze_game_news(items[0])
    print(result.model_dump_json(indent=2))
    if result.analysis is not None:
        print(result.analysis.summary)

batch = analyze_game_news_batch(items, max_items=20)
print(len(batch.real_results), len(batch.demo_results), len(batch.error_results))
```

单条函数返回 Pydantic `AnalysisResult`，可以通过 `model_dump(mode="json")` 或 `model_dump_json()` 输出 JSON。`analysis` 中包含以下八个必需字段；失败或跳过时 `analysis=None`，不填造结论：

| 字段 | 约束及含义 |
| --- | --- |
| `summary` | 模型摘要以“输入新闻提到：”开头；演示摘要以“【演示”开头 |
| `topic_category` | 八类项目话题或“其他” |
| `game_name` | 与输入游戏完全一致，未知时为 null |
| `player_concerns` | 1–6 个可能关注点，每项必须以“可能：”或“可能:”开头 |
| `community_relevance` | 严格整数，0–100；推测相关性，不是玩家讨论量 |
| `growth_ideas` | 恰好三个不同的创意，每项必须以“建议：”或“建议:”开头 |
| `evidence_urls` | 与实际提供给模型的输入链接白名单一致，不允许新增或遗漏 |
| `uncertainty` | 必须以“不确定性：”或“不确定性:”开头并说明局限 |

证据与状态规则：

- 模型只能看到输入文本和显式原始链接，没有网页抓取工具。链接表示新闻归属，不代表模型已经访问或独立核实网页。额外链接出现在证据数组或分析正文中都会被拒绝。
- 输出按 JSON 和 Pydantic 结构校验，拒绝多余字段、重复 JSON 键、错误游戏、无效评分、重复创意、缺少推测表述、截断输出、拒答及无效 JSON。不会静默修补虚构链接或不合格输出。`validate_analysis_output(raw, news_item)` 可单独执行带输入上下文的校验。
- 真实调用成功：`status="success"`、`mode="llm"`。`eligible_for_real_analysis=True` 表示真实输入的模型推断通过结构校验，**不表示结论已通过事实核查**。
- 关闭 LLM 或没有 Key：`status="demo"`、`is_demo=True`、`eligible_for_real_analysis=False`。摘要、警告和不确定性均标明演示，相关性 0 只是占位值。没有实际模型调用，因此演示 `evidence_urls=[]`；输入链接单独保留在 `input_evidence_urls`。
- API 超时、连接失败、HTTP 错误和输出不合格：`status="error"`，提供 `error_code` 与可读错误，`analysis=None`，不退回看似成功的演示结论。日志不回显 API Key、服务错误正文或原始模型输出。
- 模拟数据默认 `status="skipped"`。显式传入 `allow_mock=True` 也只返回标记了模拟输入的演示模板，始终不调用付费模型、不具备真实分析资格。

批量接口默认最多处理前 20 条，可通过 `max_items` 设置为 1–100；超限数量明确记为 `limited_count`，未处理条目不会发送给模型。每条独立处理，单条失败不阻塞后续；`input_index` 保留原列表位置。报告分为四组，禁止演示结果混入真实组：

- `real_results`：真实输入、实际调用模型且通过校验的推断结果。
- `demo_results`：演示模板，输入既可能是真实新闻，也可能是显式允许的模拟内容。
- `skipped_results`：默认跳过的模拟输入。
- `error_results`：输入、配置、API 或模型输出校验错误。

正文仅向模型提供前 16000 字符，截断会在请求和结果警告中说明。每次请求限制输出 1800 tokens，使用配置的超时和重试次数。当前模块只返回结果，不写入数据库、不覆盖新闻原始字段，也不聚合模拟互动数。

本地校验可约束结构、链接归属和推测表述，不能自动证明模型摘要在语义上忠于原文；对外发布前仍需核对输入来源和推断内容。本次开发环境未配置 LLM Key，验证使用了明确标记的演示结果与离线合成 API 响应，没有声称完成真实模型服务验收。

## 基础验收

```bash
python -m compileall -q app.py config.py collectors database services analyzers utils tests
python -m database.db
python -m pytest -q
```

测试覆盖模块导入、数据契约、Steam 参数/超时/重试、异常 JSON、RSS/Atom 解析、YAML 安全加载、无效来源隔离、缺失字段、下载与条数限制、URL 去重、模拟数据完整复现与唯一性、游戏/话题覆盖、模拟数据默认隔离、统一采集报告、数据清洗、真实/模拟分组、来源失败隔离、报告导出异常、SQLite 入库、旧库升级及事务回滚。LLM 测试覆盖八字段结构、评分、证据白名单、拒答、截断、超时、API 错误、敏感信息不回显、演示标识及批量隔离。HTTP/XML/模型响应均为明确标注的离线合成夹具，不是实际网络返回，不会写入正式数据库。

`init_db` 提供从旧版本升级的幂等兼容步骤：添加缺失的 `app_id`、来源类型、互动数、话题和情感字段，以及 URL 唯一索引，不删除历史记录。已有新闻默认标记为 `source_type="news"`，互动数保持空值。若旧库已有重复 URL，初始化会明确报错，需要人工核查重复数据后重试，不会静默删行。后续更复杂的结构变更应引入正式迁移工具；`create_all` 本身不承担表结构迁移。
