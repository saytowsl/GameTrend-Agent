"""Deterministic synthetic community discussions, never real player evidence."""

import argparse
from collections import Counter
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import logging
import random

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, field_validator

from utils.normalizer import ContentItem

logger = logging.getLogger(__name__)
DEFAULT_SEED = 42
DEFAULT_REFERENCE_TIME = datetime(2026, 12, 1, 12, tzinfo=UTC)
MOCK_SOURCE_NAME = "模拟社区（合成数据）"
MOCK_NOTICE = "全部为模拟讨论；发布时间、点赞数、评论数和情感标签均为合成值，仅用于演示和测试，禁止用于真实热点趋势结论。"

GAMES = {"CS2": 730, "Dota 2": 570, "PUBG": 578080, "Apex Legends": 1172470, "Stardew Valley": 413150}
TOPIC_CATEGORIES = ("版本更新", "角色讨论", "游戏活动", "平衡性", "游戏攻略", "匹配体验", "玩家建议", "游戏赛事")
SENTIMENTS = ("positive", "neutral", "negative")

# These are fictional discussion prompts, not claims about actual updates/events.
# Stardew Valley uses co-op lobbies and fictional community contests, not ranked PvP.
FOCUSES = {
    "CS2": {
        "版本更新": ("练习模式设置入口", "回放时间轴操作"),
        "角色讨论": ("CT角色模型轮廓", "T角色语音辨识"),
        "游戏活动": ("假设周末任务活动", "自定义地图试玩活动"),
        "平衡性": ("烟雾弹与视野博弈", "长枪和手枪的经济取舍"),
        "游戏攻略": ("Mirage中路道具练习", "Inferno回防沟通"),
        "匹配体验": ("单排队伍沟通", "五人组队等待过程"),
        "玩家建议": ("局内标记提示", "回放书签整理"),
        "游戏赛事": ("虚构社区杯赛", "民间战术挑战赛"),
    },
    "Dota 2": {
        "版本更新": ("训练房技能说明入口", "回放面板信息排列"),
        "角色讨论": ("斧王的团队定位", "水晶室女的辅助配合"),
        "游戏活动": ("假设合作任务活动", "社区阵容试玩活动"),
        "平衡性": ("辅助与核心的资源分配", "前期推进与后期阵容取舍"),
        "游戏攻略": ("辅助拉野的练习步骤", "团队视野布置路线"),
        "匹配体验": ("组排位置沟通", "新手队伍协作节奏"),
        "玩家建议": ("赛后视野信息展示", "物品推荐说明"),
        "游戏赛事": ("虚构社区邀请赛", "民间阵容挑战赛"),
    },
    "PUBG": {
        "版本更新": ("训练场标记入口", "背包操作提示布局"),
        "角色讨论": ("角色服装轮廓", "第三人称角色动作"),
        "游戏活动": ("假设周末生存任务", "社区落点探索活动"),
        "平衡性": ("近距离和远距离武器搭配", "载具转移与徒步路线取舍"),
        "游戏攻略": ("Erangel落点物资路线", "四人小队转移沟通"),
        "匹配体验": ("四排队友语音协作", "组队准备阶段的等待"),
        "玩家建议": ("物资标记可读性", "训练记录回看入口"),
        "游戏赛事": ("虚构社区生存杯", "民间小队战术赛"),
    },
    "Apex Legends": {
        "版本更新": ("训练场练习菜单", "小队状态提示布局"),
        "角色讨论": ("命脉的团队定位", "恶灵的转移配合"),
        "游戏活动": ("假设小队合作活动", "社区训练挑战活动"),
        "平衡性": ("远近距离武器组合", "进攻与支援角色的分工"),
        "游戏攻略": ("落地后的资源分配", "遭遇战撤离沟通"),
        "匹配体验": ("单排标记沟通", "三人小队等待体验"),
        "玩家建议": ("复活信号显示", "训练场练习进度记录"),
        "游戏赛事": ("虚构社区小队杯", "民间配合挑战赛"),
    },
    "Stardew Valley": {
        "版本更新": ("农场物品整理入口", "联机设置说明布局"),
        "角色讨论": ("阿比盖尔的剧情选择", "塞巴斯蒂安的日程互动"),
        "游戏活动": ("假设农场合作活动", "社区装饰作品展示活动"),
        "平衡性": ("不同作物的时间投入取舍", "矿洞探索与农场经营分工"),
        "游戏攻略": ("春季农场规划步骤", "矿洞补给准备路线"),
        "匹配体验": ("联机农场房间连接", "跨时区朋友的联机协作"),
        "玩家建议": ("联机任务留言板", "箱子分类标记"),
        "游戏赛事": ("虚构社区钓鱼赛", "民间速通挑战赛"),
    },
}

VIEWS = {
    "版本更新": {
        "positive": "这个假设版本减少了重复操作，我愿意继续体验",
        "neutral": "我想先对照虚构改动清单，再安排体验",
        "negative": "这次虚构改动增加了适应成本，希望先保留旧设置",
    },
    "角色讨论": {
        "positive": "这样的演示表现更有辨识度，我很喜欢",
        "neutral": "想比较不同角色的表现，再决定个人偏好",
        "negative": "我觉得演示表现略显单一，希望增加可选风格",
    },
    "游戏活动": {
        "positive": "这个假设活动目标清晰，愿意和朋友一起参加",
        "neutral": "先了解这个假设活动的规则和奖励，再决定投入多少时间",
        "negative": "若这个假设活动的重复任务太多，我可能不会每天参与",
    },
    "平衡性": {
        "positive": "这个假设调整让选择更丰富，我支持继续小范围测试",
        "neutral": "建议先做分组体验，再讨论这个假设调整是否合理",
        "negative": "如果假设调整幅度太大，已有玩法可能受到挤压",
    },
    "游戏攻略": {
        "positive": "这条演示思路分步骤很清楚，我准备试一试",
        "neutral": "希望补充演示思路的适用条件和替代方案，方便复现",
        "negative": "这份演示路线对新手不够友好，缺少失败后的补救",
    },
    "匹配体验": {
        "positive": "这段模拟组队体验沟通顺畅，我愿意继续和队友配合",
        "neutral": "希望记录模拟等待和连接阶段，区分各类体验问题",
        "negative": "这段模拟组队体验里等待偏长，希望能提前看到进度",
    },
    "玩家建议": {
        "positive": "这个演示建议能减少不必要的操作，我赞成",
        "neutral": "希望先收集不同使用习惯，再确定这个演示建议的优先级",
        "negative": "我担心这个演示方案增加界面负担，建议先精简",
    },
    "游戏赛事": {
        "positive": "这场虚构社区赛事强调协作，我愿意观看",
        "neutral": "想先了解这场虚构比赛的规则和观赛信息",
        "negative": "这份虚构赛程安排太紧，希望给参赛者更多休息",
    },
}


class MockGenerationOptions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    count: int = Field(default=80, ge=50, le=100, strict=True)
    seed: int = Field(default=DEFAULT_SEED, strict=True)
    reference_time: AwareDatetime = DEFAULT_REFERENCE_TIME

    @field_validator("reference_time")
    @classmethod
    def normalize_reference_time(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


def generate_mock_discussions(
    count: int = 80, *, seed: int = DEFAULT_SEED,
    reference_time: datetime = DEFAULT_REFERENCE_TIME,
) -> list[ContentItem]:
    """Generate 50–100 fully reproducible records without network or DB writes.

    A local RNG leaves global random state untouched. Fixed publication AND
    collection times keep the entire model reproducible. Each game/topic pair
    cycles through distinct sentiment texts, rather than adding numeric suffixes.
    """
    options = MockGenerationOptions(count=count, seed=seed, reference_time=reference_time)
    rng = random.Random(options.seed)
    games = list(GAMES)
    topics = list(TOPIC_CATEGORIES)
    rng.shuffle(games)
    rng.shuffle(topics)
    batch_key = sha256(f"v1|{options.seed}|{options.reference_time.isoformat()}".encode()).hexdigest()[:16]
    occurrences: Counter[tuple[str, str]] = Counter()
    sentiment_orders: dict[tuple[str, str], list[str]] = {}
    items = []
    for index in range(options.count):
        game = games[index % len(games)]
        topic = topics[(index // len(games) + index % len(games)) % len(topics)]
        pair = (game, topic)
        if pair not in sentiment_orders:
            sentiment_orders[pair] = rng.sample(SENTIMENTS, len(SENTIMENTS))
        sentiment = sentiment_orders[pair][occurrences[pair]]
        occurrences[pair] += 1
        focus = rng.choice(FOCUSES[game][topic])
        content = f"【模拟讨论】{game}：关于{focus}，{VIEWS[topic][sentiment]}。"
        items.append(ContentItem(
            source_name=MOCK_SOURCE_NAME, source_url=None,
            external_id=f"mock-community:v1:{batch_key}:{index + 1:03d}",
            title=f"【模拟】{game} · {topic} · {focus}", content=content,
            game_name=game, app_id=GAMES[game], source_type="community",
            published_at=options.reference_time - timedelta(seconds=rng.randint(60, 7 * 24 * 60 * 60)),
            collected_at=options.reference_time,
            like_count=rng.randint(0, 1500), comment_count=rng.randint(0, 200),
            topic_category=topic, sentiment=sentiment, is_mock=True,
        ))
    logger.warning("已生成 %s 条模拟社区数据 seed=%s reference_time=%s。%s",
                   len(items), options.seed, options.reference_time.isoformat(), MOCK_NOTICE)
    return items


def main() -> int:
    parser = argparse.ArgumentParser(description="生成并入库模拟社区讨论；禁止用于真实热点趋势结论")
    parser.add_argument("--count", type=int, default=80, help="生成条数，50–100，默认 80")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定随机种子，默认 42")
    parser.add_argument("--reference-time", type=datetime.fromisoformat, default=DEFAULT_REFERENCE_TIME,
                        help="固定模拟时间基准，必须包含时区；默认 2026-12-01T12:00:00+00:00")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        items = generate_mock_discussions(arguments.count, seed=arguments.seed,
                                          reference_time=arguments.reference_time)
    except ValidationError as error:
        logger.error("模拟数据参数无效：%s", error)
        return 1
    from services.ingestion_service import save_content_items

    storage = save_content_items(items)
    print(json.dumps({
        "notice": MOCK_NOTICE, "generated_count": len(items), "seed": arguments.seed,
        "reference_time": arguments.reference_time.isoformat(), "storage": storage.model_dump(),
        "samples": [item.model_dump(mode="json") for item in items[:10]],
    }, ensure_ascii=False, indent=2))
    return int(bool(storage.failed_count))


if __name__ == "__main__":
    raise SystemExit(main())
