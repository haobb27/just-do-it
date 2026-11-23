"""Fictional cross-domain records for PostgreSQL integration and browser verification."""

from datetime import date, datetime, time, timezone

from sqlalchemy import select, text

from app.database import get_settings, session_scope
from app.models import Event, ImpactRelation, NewsItem, Source, utcnow
from app.schemas import AnalysisOutput
from app.services.analysis import persist_event
from app.services.event_candidates import discover_candidates
from app.services.translations import news_task
from app.translation_models import TranslationCache
from app.world_schemas import WorldEventInfo

BASE = "https://v23-fixtures.invalid"
SOURCE = "FutureLens V2.3 Synthetic Corpus"
CASES = (
    ("ai", "ai", "North Lab moves compute schedules", "北岸实验室调整算力调度", "North Lab",
     "North Lab moves batch tasks to off-peak hours in the pilot.", "测试设定：北岸实验室试行错峰运算。",
     "CA", 5, "technology_release"),
    ("energy", "energy_climate", "Harbor Grid pilots balancing allocations", "港湾电网试验调峰配额", "Harbor Grid",
     "Harbor Grid sets monthly balancing allocations for pilot participants.", "测试设定：港湾电网记录试点参与者的月度调峰配额。",
     "CA", 4, "energy_event"),
    ("finance", "finance", "Harbor market records bond yields", "港湾市场记录债券收益率", "Harbor Exchange",
     "Harbor Exchange reports bond yields for the pilot.", "测试设定：港湾交易所发布试点债券收益率。",
     "CA", 3, "market_event"),
    ("macro", "macroeconomics", "Harbor office releases inflation reading", "港湾统计处公布通胀读数", "Harbor Office",
     "Harbor Office publishes an inflation reading for the pilot.", "测试设定：港湾统计处公布试点通胀读数。",
     "GB", 3, "statistical_release"),
    ("diplomacy", "international_politics", "Delegation resumes diplomatic talks", "代表团恢复外交会谈", "Harbor Delegation",
     "Harbor Delegation opens diplomatic talks on scheduling.", "测试设定：港湾代表团开启日程会谈。",
     "GB", 2, "diplomatic_event"),
    ("geo", "geopolitics", "Port Authority publishes sanctions scenario", "港口管理局演练制裁情景", "Port Authority",
     "Port Authority publishes a sanctions scenario; the talks note is at " + BASE + "/diplomacy",
     "测试设定：港口管理局发布制裁演练情景，并引用会谈纪要。",
     "JP", 4, "diplomatic_event"),
    ("policy", "policy_regulation", "Committee circulates chip licensing draft", "委员会分发芯片许可草案", "Harbor Committee",
     "Harbor Committee proposes chip licensing rules for the simulation.", "测试设定：港湾委员会提出芯片许可规则。",
     "EU", 4, "legislation"),
    ("culture", "culture_society", "Museum publishes chip exhibit program", "博物馆公布芯片展览安排", "Harbor Museum",
     "Harbor Museum displays chip artifacts as part of a public exhibit.", "测试设定：港湾博物馆展出芯片藏品。",
     "EU", 2, "social_event"),
)


def seed_corpus(db):
    db.execute(text("SELECT pg_advisory_xact_lock(710024)"))
    source = db.scalar(select(Source).where(Source.name == SOURCE))
    if source is None:
        source = Source(name=SOURCE, feed_url="", website_url=BASE, adapter_type="demo",
                        source_kind="demo", usage_notes="虚构测试语料，所有内容与链接仅用于验收。", enabled=False)
        db.add(source)
        db.flush()
    corpus = {}
    for day, case in enumerate((*CASES, CASES[0]), start=1):
        key, domain, title, title_zh, entity, excerpt, summary_zh, region, importance, event_type = case
        external_id = key if day <= len(CASES) else "repeat-ai"
        news = db.scalar(select(NewsItem).where(NewsItem.source_id == source.id, NewsItem.external_id == external_id))
        if news is not None:
            assert news.is_demo and news.event.is_demo
            corpus[external_id] = news.event
            continue
        occurred = date(2026, 11, day if external_id != "repeat-ai" else 1)
        published = date(2026, 11, day + 1)
        url = f"{BASE}/{key}"
        news = NewsItem(source=source, title=title, summary=excerpt, url=url, external_id=external_id,
                        is_demo=True, domain=domain, published_at=datetime.combine(published, time(12), timezone.utc))
        db.add(news)
        db.flush()
        task = news_task(news)
        db.add(TranslationCache(key=task.key, news_id=news.id, source_hash=task.source_hash, source_language="en",
                                status="translated", method="synthetic-fixture", updated_at=utcnow(),
                                content={"title_zh": title_zh, "summary_zh": summary_zh}))
        entities = [{"name": entity, "entity_type": "organization"}]
        impacts, paths = [], None
        if external_id == "ai":
            targets = ["调峰观察组", "信贷观察组"]
            entities.extend({"name": target, "entity_type": "other"} for target in targets)
            impacts = [{"target": target, "description": f"{target}记录情景中的变化。", "direction": "unknown",
                        "kind": "assumption", "evidence_indices": [0]} for target in targets]
            paths = [
                {"change_indices": [0], "parent_indices": [], "reasoning": "虚构案例的直接路径。", "uncertainties": ["待核验"]},
                {"change_indices": [], "parent_indices": [0], "reasoning": "虚构案例的间接路径。", "uncertainties": ["待核验"]},
            ]
        output = AnalysisOutput(
            summary=excerpt, summary_kind="assumption", entities=entities,
            changes=[{"description": excerpt, "kind": "assumption", "evidence_indices": [0]}],
            evidence=[{"quote": excerpt, "url": url, "kind": "assumption"}], impacts=impacts, impact_paths=paths,
            uncertainties=["虚构测试设定，不是现实新闻或证据。"],
        )
        metadata = WorldEventInfo(
            domains=[domain], event_type=event_type, published_on=published, occurred_on=occurred, regions=[region],
            keywords=["错峰演练"] if key == "ai" else [], importance=importance, source_id=source.id,
            evidence_standard="虚构资料，仅验证工作流。", reference_url=url,
        )
        corpus[external_id] = persist_event(db, news, output, provider=None, model_name=None, demo=True, world=metadata)
    for impact in db.scalars(select(ImpactRelation).where(ImpactRelation.event_id == corpus["ai"].id)):
        target = {"调峰观察组": "energy", "信贷观察组": "finance"}[impact.target]
        target_id = corpus[target].id
        assert impact.target_event_id in (None, target_id)
        impact.target_event_id = target_id
    db.flush()
    discover_candidates(db, corpus["ai"])
    return corpus


if __name__ == "__main__":
    import json

    assert get_settings().llm_max_calls == 0 and get_settings().llm_provider == "disabled"
    with session_scope() as session:
        location = session.execute(text("SELECT inet_server_port(), current_database()")).one()
        assert location == (55434, "futurelens_v23_test"), "Fixture CLI requires the isolated V2.3 browser database"
        events = seed_corpus(session)
        assert all(isinstance(event, Event) and event.is_demo for event in events.values())
        session.commit()
        print(json.dumps({key: str(event.id) for key, event in events.items()}))
