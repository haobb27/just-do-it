"""Entity intelligence index and chronological per-entity event/impact timeline."""
from collections import Counter
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.errors import AppError
from app.models import (
    Entity,
    Event,
    EventChange,
    ImpactDetail,
    ImpactRelation,
    event_entities,
)
from app.world_schemas import DOMAINS


def list_entities(
    db: Session,
    *,
    q: str | None = None,
    entity_type: str | None = None,
    domain: str | None = None,
    include_demo: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    event_filter = [Event.domain.in_(DOMAINS)]
    if not include_demo:
        event_filter.append(Event.is_demo.is_(False))
    if domain:
        event_filter.append(Event.domain == domain)

    base = (
        select(
            Entity.id,
            Entity.name,
            Entity.entity_type,
            Entity.domain,
            func.count(func.distinct(Event.id)).label("event_count"),
            func.max(Event.created_at).label("latest_event_at"),
        )
        .join(event_entities, event_entities.c.entity_id == Entity.id)
        .join(Event, Event.id == event_entities.c.event_id)
        .where(*event_filter)
        .group_by(Entity.id)
    )
    if entity_type:
        base = base.where(Entity.entity_type == entity_type)
    if q and q.strip():
        base = base.where(Entity.name.ilike(f"%{q.strip()}%"))

    sub = base.subquery()
    total = db.scalar(select(func.count()).select_from(sub)) or 0
    rows = db.execute(
        select(sub)
        .order_by(sub.c.event_count.desc(), sub.c.latest_event_at.desc(), sub.c.name.asc())
        .offset(offset)
        .limit(limit)
    ).all()

    entity_ids = [row.id for row in rows]
    impact_counts: dict[UUID, int] = {}
    if entity_ids:
        imp_rows = db.execute(
            select(ImpactDetail.target_entity_id, func.count(ImpactDetail.impact_id))
            .join(ImpactRelation, ImpactRelation.id == ImpactDetail.impact_id)
            .join(Event, Event.id == ImpactRelation.event_id)
            .where(ImpactDetail.target_entity_id.in_(entity_ids), *event_filter)
            .group_by(ImpactDetail.target_entity_id)
        ).all()
        impact_counts = {eid: cnt for eid, cnt in imp_rows}

    items = [
        {
            "id": str(row.id),
            "name": row.name,
            "entity_type": row.entity_type,
            "domain": row.domain,
            "event_count": row.event_count,
            "impact_count": impact_counts.get(row.id, 0),
            "latest_event_at": row.latest_event_at.isoformat() if row.latest_event_at else None,
        }
        for row in rows
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def get_entity_timeline(db: Session, entity_id: UUID, *, include_demo: bool = False) -> dict:
    entity = db.get(Entity, entity_id)
    if entity is None:
        raise AppError("ENTITY_NOT_FOUND", "没有找到该实体档案。", 404)

    # Events referencing this entity via event_entities OR as an impact target
    from_links = select(event_entities.c.event_id).where(event_entities.c.entity_id == entity_id)
    from_impacts = (
        select(ImpactRelation.event_id)
        .join(ImpactDetail, ImpactDetail.impact_id == ImpactRelation.id)
        .where(ImpactDetail.target_entity_id == entity_id)
    )
    conditions = [Event.id.in_(from_links.union(from_impacts)), Event.domain.in_(DOMAINS)]
    if not include_demo:
        conditions.append(Event.is_demo.is_(False))

    events = list(
        db.scalars(
            select(Event)
            .options(joinedload(Event.entities), joinedload(Event.news))
            .where(*conditions)
        ).unique()
    )
    events.sort(
        key=lambda ev: ((ev.news.published_at if ev.news and ev.news.published_at else ev.created_at), ev.created_at),
        reverse=True,
    )

    event_ids = [ev.id for ev in events]
    changes_by_event: dict[UUID, list[dict]] = {}
    impacts_by_event: dict[UUID, list[dict]] = {}
    if event_ids:
        for ch in db.scalars(
            select(EventChange).where(EventChange.event_id.in_(event_ids)).order_by(EventChange.created_at)
        ):
            changes_by_event.setdefault(ch.event_id, []).append({
                "id": str(ch.id),
                "description": ch.description,
                "kind": ch.kind,
            })
        for rel, det in db.execute(
            select(ImpactRelation, ImpactDetail)
            .join(ImpactDetail, ImpactDetail.impact_id == ImpactRelation.id)
            .where(ImpactRelation.event_id.in_(event_ids), ImpactDetail.target_entity_id == entity_id)
            .order_by(ImpactRelation.created_at)
        ):
            impacts_by_event.setdefault(rel.event_id, []).append({
                "id": str(rel.id),
                "description": rel.description,
                "direction": rel.direction,
                "kind": rel.kind,
                "reasoning": det.reasoning,
                "uncertainties": det.uncertainties or [],
            })

    co_counts: Counter[tuple[str, str, str]] = Counter()
    timeline = []
    total_impacts = 0
    for ev in events:
        co_entities = []
        for other in ev.entities:
            if other.id != entity.id:
                co_counts[(str(other.id), other.name, other.entity_type)] += 1
                co_entities.append({"id": str(other.id), "name": other.name, "entity_type": other.entity_type})
        ev_impacts = impacts_by_event.get(ev.id, [])
        total_impacts += len(ev_impacts)
        ev_date = (ev.news.published_at if ev.news and ev.news.published_at else ev.created_at)
        timeline.append({
            "event_id": str(ev.id),
            "date": ev_date.strftime("%Y-%m-%d") if ev_date else None,
            "published_at": ev.news.published_at.isoformat() if ev.news and ev.news.published_at else None,
            "title": ev.title,
            "summary": ev.summary,
            "domain": ev.domain,
            "source_name": ev.news.source.name if ev.news and ev.news.source else None,
            "url": ev.news.url if ev.news else None,
            "changes": changes_by_event.get(ev.id, []),
            "impacts_on_entity": ev_impacts,
            "co_entities": co_entities,
        })

    related_entities = [
        {"id": eid, "name": name, "entity_type": etype, "shared_events": count}
        for (eid, name, etype), count in co_counts.most_common(12)
    ]

    return {
        "entity": {
            "id": str(entity.id),
            "name": entity.name,
            "entity_type": entity.entity_type,
            "domain": entity.domain,
            "event_count": len(events),
            "impact_count": total_impacts,
        },
        "related_entities": related_entities,
        "timeline": timeline,
    }
