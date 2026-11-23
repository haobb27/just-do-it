from sqlalchemy import select, text
from v21_pilot import JU_EXCERPT, JU_URL, SUBJECT

from app.models import Entity
from app.schemas import AnalysisOutput
from app.world_pilot import EU, import_pilot, official, quote, record_event


def import_candidate_pilot(db):
    if db.scalar(text("SELECT current_database()")) not in {"futurelens_test", "futurelens_v22_test"}:
        raise RuntimeError("Candidate fixture requires a dedicated test database")
    policy, _ = import_pilot(db)
    subject = db.scalar(select(Entity).where(Entity.name == SUBJECT, Entity.entity_type == "other", Entity.domain == policy.domain))
    if subject is None:
        subject = Entity(name=SUBJECT, entity_type="other", domain=policy.domain)
        db.add(subject)
    if subject not in policy.entities:
        policy.entities.append(subject)
    db.flush()
    joint, _ = record_event(db, publisher=policy.news.source.name, website=EU, url=JU_URL, title="欧委会启动芯片联合事业",
                            excerpt=JU_EXCERPT, domain=policy.domain, classification={
                                "domains": [policy.domain], "event_type": "technology_release", "published_on": "2023-11-30",
                                "evidence_standard": "以欧委会公告日期与原句为准。", "reference_url": JU_URL,
                            }, analysis=AnalysisOutput(summary=JU_EXCERPT, summary_kind="official_statement",
                                changes=[official(JU_EXCERPT, 0)], entities=[{"name": SUBJECT, "entity_type": "other"}],
                                evidence=[quote(JU_EXCERPT, JU_URL)], impacts=[], uncertainties=["执行效果待观察。"]))
    return policy, joint
