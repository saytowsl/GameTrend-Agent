"""Deterministic synthetic corpus; never written to the production database."""

from datetime import datetime, timedelta
from hashlib import sha256
import json

from sqlalchemy import create_engine

from database.db import init_db
from services.ingestion_service import save_content_items
from utils.normalizer import ContentItem
from tests.agent_evaluation.dataset import AS_OF

FIXTURE_VERSION = "synthetic-corpus-v1"
GAMES = {"CS2":730,"Dota 2":570,"PUBG":578080,"Apex Legends":1172470,"Stardew Valley":413150}


def corpus(profile="standard"):
    if profile in {"empty","broken"}:
        return []
    now=datetime.fromisoformat(AS_OF)
    rows=[]
    for game,appid in GAMES.items():
        slug=game.casefold().replace(" ","-")
        if profile != "mock_only":
            for index in range(2):
                rows.append(ContentItem(game_name=game,app_id=appid,source_name=f"Synthetic publisher {index+1}",
                    external_id=f"{slug}-patch-{index}",source_url=f"https://fixture-{index+1}.invalid/{slug}/patch742",
                    title=f"{game} Patch 7.42 Update",content=f"{game} patch 7.42 fixes matchmaking crashes. Ranked matches receive gameplay balance changes to maps and weapons.",
                    published_at=now-timedelta(hours=3-index),collected_at=now-timedelta(minutes=30),is_mock=False))
            rows.append(ContentItem(game_name=game,app_id=appid,source_name="Synthetic publisher 1",external_id=f"{slug}-event",
                source_url=f"https://fixture-1.invalid/{slug}/event",title=f"{game} limited-time event rewards",
                content=f"{game} event rewards support a new gameplay mode. Teams can play event matches and review the schedule.",
                published_at=now-timedelta(hours=1),collected_at=now-timedelta(minutes=20),is_mock=False))
            if profile != "no_comments":
                for index,text in enumerate(("匹配等待太长，希望增加排队进度提示。","新版本匹配正常，暂时没有其他建议。")):
                    rows.append(ContentItem(game_name=game,app_id=appid,source_name="Synthetic real-contract comments",
                        external_id=f"{slug}-comment-{index}",source_type="community",source_url=f"https://feedback.invalid/{slug}/{index}",
                        title=f"{game} community feedback",content=text,published_at=now-timedelta(hours=1),
                        collected_at=now-timedelta(minutes=10),is_mock=False,topic_category="玩家反馈",sentiment="negative" if index==0 else "neutral"))
        rows.append(ContentItem(game_name=game,app_id=appid,source_name="模拟社区（合成数据）",external_id=f"{slug}-mock",
            title=f"【模拟】{game} 反馈",content="【模拟】希望增加演示奖励，不是真实玩家意见。",source_type="community",
            published_at=now-timedelta(hours=1),collected_at=now-timedelta(minutes=5),is_mock=True,
            like_count=9,comment_count=3,topic_category="玩家建议",sentiment="neutral"))
    return rows


def fixture_hash(profile):
    return sha256(json.dumps([row.model_dump(mode="json") for row in corpus(profile)],ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def make_engine(path,profile):
    engine=create_engine("sqlite:///"+str(path))
    if profile != "broken":
        init_db(engine)
        rows=corpus(profile)
        if rows:
            report=save_content_items(rows,engine)
            assert report.inserted_count==len(rows)
    return engine
