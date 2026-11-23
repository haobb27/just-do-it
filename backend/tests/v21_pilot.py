"""Primary-source examples for V2.1, imported only into dedicated test databases."""

from sqlalchemy import select, text

from app.models import Entity
from app.schemas import AnalysisOutput
from app.world_pilot import EU, import_pilot, official, quote, record_event

JU_URL = EU + "/en/news/commission-launches-chips-joint-undertaking-under-european-chips-act"
JU_EXCERPT = "Commission launches Chips Joint Undertaking under the European Chips Act"
AI_URL = EU + "/en/news/seven-consortia-selected-establish-ai-factories-which-will-boost-ai-innovation-eu"
AI_EXCERPT = "selected seven proposals to establish and operate the first AI Factories across Europe"
SUBJECT = "European Chips Act"


def import_link_pilot(db):
    assert db.scalar(text("SELECT current_database()")) in {"futurelens_test", "futurelens_v21_test"}
    policy, macro = import_pilot(db)
    samples = (
        ("欧委会启动芯片联合事业", JU_EXCERPT, JU_URL, "technology_policy", "2023-11-30", SUBJECT),
        ("欧盟公布首批 AI 工厂遴选结果", AI_EXCERPT, AI_URL, "ai", "2024-12-10", "EuroHPC"),
    )
    added = []
    for title, excerpt, url, domain, date, entity in samples:
        event, _ = record_event(
            db, publisher=policy.news.source.name, website=EU, url=url, title=title, excerpt=excerpt,
            domain=domain, classification={"domains": [domain], "event_type": "technology_release", "published_on": date,
                                          "evidence_standard": "以欧委会公告公布日期与原句为准。", "reference_url": url},
            analysis=AnalysisOutput(summary=excerpt, summary_kind="official_statement", changes=[official(excerpt, 0)],
                                    entities=[{"name": entity, "entity_type": "other"}], evidence=[quote(excerpt, url)],
                                    impacts=[], uncertainties=["公告的后续执行效果有待观察。"]),
        )
        added.append(event)
    joint, ai = added
    entity = db.scalars(select(Entity).where(Entity.name == SUBJECT, Entity.domain == "technology_policy")).one()
    # Both saved official excerpts name this exact law. The existing production event is untouched.
    if entity not in policy.entities:
        policy.entities.append(entity)
    db.flush()
    return policy, macro, joint, ai, entity
