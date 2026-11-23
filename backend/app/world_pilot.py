"""Import reviewed public historical records for the two world-event pilots."""

import json
from hashlib import sha256

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.database import session_scope
from app.models import Event, ImpactDetail, ImpactRelation, NewsItem, Source
from app.schemas import AnalysisOutput
from app.services.analysis import persist_event
from app.world_schemas import WorldEventInfo, WorldRelationInfo

ECB = "https://www.ecb.europa.eu"
ECB_URL = ECB + "/press/pr/date/2023/html/ecb.mp230914~aab39f8c21.en.html"
EU = "https://digital-strategy.ec.europa.eu"
CHIPS_URL = EU + "/en/news/digital-sovereignty-european-chips-act-enters-force"
CHIPS_TEXT = "Digital sovereignty: European Chips Act enters into force"
DESIGN_TEXT = "stimulate the European design ecosystem"
ECB_TEXT = "raise the three key ECB interest rates by 25 basis points"


def record_event(db, *, publisher, website, url, title, excerpt, domain, classification, analysis):
    db.execute(insert(Source).values(
        name=publisher, adapter_type="curated_official", feed_url="", website_url=website,
        source_kind="official", usage_notes="人工核对的官方历史公告，保存短引、原文链接和公告日期。", enabled=False,
    ).on_conflict_do_nothing(index_elements=[Source.name]))
    source = db.scalars(select(Source).where(Source.name == publisher)).one()
    if (source.source_kind, source.website_url, source.adapter_type) != ("official", website, "curated_official"):
        raise ValueError("Pilot publisher conflicts with an existing source")
    key = sha256(url.encode()).hexdigest()
    news = db.scalar(select(NewsItem).where(NewsItem.source_id == source.id, NewsItem.external_id == key))
    if news is not None:
        if news.event is None or news.event.generation_method != "curated_official":
            raise ValueError("Existing source record is not the reviewed pilot")
        return news.event, False
    context = WorldEventInfo(source_id=source.id, **classification)
    if domain not in context.domains:
        raise ValueError("The primary domain must be included in the classifications")
    # Announcement dates are available; release times are not recorded in this import.
    news = NewsItem(
        source=source, external_id=key, title=title, summary=excerpt, url=url, official_url=url,
        source_category="press_release", domain=domain, is_demo=False,
    )
    db.add(news)
    db.flush()
    event = persist_event(db, news, analysis, provider=None, model_name=None, generation_method="curated_official")
    event.world = context.model_dump(mode="json")
    event.prompt_version = "curated-official-v2"
    return event, True


def official(description, ref):
    return {"description": description, "kind": "official_statement", "evidence_indices": [ref]}


def quote(text, url):
    return {"quote": text, "url": url, "kind": "official_statement"}


def import_pilot(db: Session) -> tuple[Event, Event]:
    db.execute(text("SELECT pg_advisory_xact_lock(710019)"))
    macro, macro_created = record_event(
        db, publisher="欧洲中央银行 · 官方历史公告", website=ECB, url=ECB_URL,
        title="欧洲央行 2023 年 9 月利率决议", excerpt=ECB_TEXT, domain="macroeconomics",
        classification={
            "domains": ["macroeconomics"], "event_type": "monetary_policy", "published_on": "2023-09-14",
            "evidence_standard": "以央行决议和官方利率序列核对，区分公告日期、实际生效日期与资金成本推断。",
            "reference_url": ECB + "/stats/policy_and_exchange_rates/key_ecb_interest_rates/html/index.en.html",
        },
        analysis=AnalysisOutput(
            summary=ECB_TEXT, summary_kind="official_statement", changes=[official(ECB_TEXT, 0)],
            entities=[{"name": "欧洲中央银行", "entity_type": "organization"}],
            evidence=[quote(ECB_TEXT, ECB_URL)],
            impacts=[{"target": "欧洲中央银行", "description": "政策利率变动可以通过官方利率序列核对。",
                      "kind": "inference", "direction": "unknown", "evidence_indices": [0]}],
            impact_paths=[{"change_indices": [0], "parent_indices": [], "reasoning": "以央行公告及官方序列核对。",
                           "uncertainties": ["政策利率与实际融资利率使用不同统计口径。"]}],
            uncertainties=["政策利率与个别企业的融资成本由不同口径记录。"],
        ),
    )
    if macro_created:
        detail = db.scalars(select(ImpactDetail).join(ImpactRelation).where(ImpactRelation.event_id == macro.id)).one()
        detail.world = WorldRelationInfo(
            relation_type="policy_channel", target_domain="macroeconomics", starts_on="2023-09-20",
        ).model_dump(mode="json", exclude={"related_event_id"})
    descriptions = [
        "法案生效后，设计支持措施有了政策依据，具体项目取决于执行。",
        "同期欧元区利率变化可作为芯片设计投资的融资环境背景。",
        "观察政策执行与融资环境两方面资料，判断有无新公布的设计支持项目。",
    ]
    targets = ["欧洲半导体设计生态", "欧元区融资环境", "欧洲半导体设计生态"]
    policy, created = record_event(
        db, publisher="欧盟委员会 · 官方科技政策公告", website=EU, url=CHIPS_URL,
        title=CHIPS_TEXT, excerpt=DESIGN_TEXT, domain="technology_policy",
        classification={
            "domains": ["technology_policy", "macroeconomics"], "event_type": "legislation", "published_on": "2023-09-21",
            "evidence_standard": "以官方公告和法规正文核对生效与执行口径，实施效果须另有资料。",
            "reference_url": "https://eur-lex.europa.eu/eli/reg/2023/1781/oj/eng",
        },
        analysis=AnalysisOutput(
            summary=CHIPS_TEXT, summary_kind="official_statement", changes=[official(CHIPS_TEXT, 0), official(DESIGN_TEXT, 1)],
            entities=[{"name": target, "entity_type": "other"} for target in dict.fromkeys(targets)],
            evidence=[quote(CHIPS_TEXT, CHIPS_URL), quote(DESIGN_TEXT, CHIPS_URL)],
            impacts=[{"target": target, "description": description, "kind": "inference",
                      "direction": "unknown", "evidence_indices": refs}
                     for target, description, refs in zip(targets, descriptions, [[0], [1], [0, 1]], strict=True)],
            impact_paths=[
                {"change_indices": [0], "parent_indices": [], "reasoning": "公告确认法案生效。",
                 "uncertainties": ["生效日期不足以确定具体项目进度。"]},
                {"change_indices": [1], "parent_indices": [], "reasoning": "将设计支持目标与同期央行公告并列为两个观察条件。",
                 "uncertainties": ["目前的原文不包含项目融资成本、相关系数或因果效应。"]},
                {"change_indices": [], "parent_indices": [0, 1], "reasoning": "把两条信息作为同一验证命题的观察背景。",
                 "uncertainties": ["尚无项目级数据来量化任何路径。"]},
            ],
            uncertainties=["立法生效、措施公布和实际经济结果分别判断。"],
        ),
    )
    if created:
        rows = db.execute(select(ImpactRelation, ImpactDetail).join(ImpactDetail).where(ImpactRelation.event_id == policy.id))
        metadata = {
            descriptions[0]: ("policy_channel", "technology_policy"),
            descriptions[1]: ("contextual_association", "macroeconomics"),
            descriptions[2]: ("operational_dependency", "technology_policy"),
        }
        for impact, detail in rows:
            relation_type, target_domain = metadata[impact.description]
            if relation_type == "contextual_association":
                impact.target_event_id = macro.id
            detail.world = WorldRelationInfo(
                relation_type=relation_type, target_domain=target_domain,
                starts_on="2023-09-21", ends_on="2024-09-21",
            ).model_dump(mode="json", exclude={"related_event_id"})
    db.flush()
    return policy, macro


if __name__ == "__main__":
    with session_scope() as session, session.begin():
        events = import_pilot(session)
        print(json.dumps([{"id": str(event.id), "domain": event.domain} for event in events]))
