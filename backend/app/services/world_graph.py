"""Cross-event world causal graph payload unifying events, shared entity hubs, explicit links, and historical context."""
from collections import defaultdict
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.event_link_models import EventLink
from app.models import Event, Forecast, ImpactRelation, event_entities
from app.world_schemas import DOMAINS


def build_world_graph(
    db: Session,
    *,
    domain: str | None = None,
    entity_id: UUID | None = None,
    include_demo: bool = False,
    limit_events: int = 30,
) -> dict:
    conditions = [Event.domain.in_(DOMAINS)]
    if not include_demo:
        conditions.append(Event.is_demo.is_(False))
    if domain:
        conditions.append(Event.domain == domain)
    if entity_id:
        conditions.append(
            Event.id.in_(select(event_entities.c.event_id).where(event_entities.c.entity_id == entity_id))
        )

    events = list(
        db.scalars(
            select(Event)
            .options(joinedload(Event.entities), joinedload(Event.news))
            .where(*conditions)
            .order_by(Event.created_at.desc(), Event.id)
            .limit(limit_events)
        ).unique()
    )

    event_ids = [ev.id for ev in events]
    event_id_set = set(event_ids)

    impact_counts: dict[UUID, int] = {}
    forecast_counts: dict[UUID, int] = {}
    if event_ids:
        impact_counts = dict(
            db.execute(
                select(ImpactRelation.event_id, func.count(ImpactRelation.id))
                .where(ImpactRelation.event_id.in_(event_ids))
                .group_by(ImpactRelation.event_id)
            ).all()
        )
        forecast_counts = dict(
            db.execute(
                select(Forecast.event_id, func.count(Forecast.id))
                .where(Forecast.event_id.in_(event_ids), Forecast.definition.is_not(None))
                .group_by(Forecast.event_id)
            ).all()
        )

    nodes = []
    entity_events: dict[UUID, list[UUID]] = defaultdict(list)
    entity_meta: dict[UUID, tuple[str, str]] = {}

    for ev in events:
        ev_date = (ev.news.published_at if ev.news and ev.news.published_at else ev.created_at)
        nodes.append({
            "id": f"event:{ev.id}",
            "node_type": "event",
            "event_id": str(ev.id),
            "title": ev.title,
            "summary": ev.summary[:220],
            "domain": ev.domain,
            "date": ev_date.strftime("%Y-%m-%d") if ev_date else None,
            "source_name": ev.news.source.name if ev.news and ev.news.source else None,
            "impact_count": impact_counts.get(ev.id, 0),
            "forecast_count": forecast_counts.get(ev.id, 0),
        })
        for ent in ev.entities:
            entity_events[ent.id].append(ev.id)
            entity_meta[ent.id] = (ent.name, ent.entity_type)

    # Keep only entity hubs linking >= 2 events (or the explicitly filtered entity)
    edges = []
    hub_count = 0
    for eid, ev_list in entity_events.items():
        if len(ev_list) >= 2 or (entity_id is not None and eid == entity_id):
            name, etype = entity_meta[eid]
            hub_id = f"entity:{eid}"
            nodes.append({
                "id": hub_id,
                "node_type": "entity",
                "entity_id": str(eid),
                "title": name,
                "entity_type": etype,
                "event_count": len(ev_list),
            })
            hub_count += 1
            for ev_id in ev_list:
                edges.append({
                    "id": f"ent:{eid}->{ev_id}",
                    "source": hub_id,
                    "target": f"event:{ev_id}",
                    "edge_type": "shared_entity",
                    "label": name,
                })

    # Explicit reviewed cross-event links
    explicit_count = 0
    if event_ids:
        links = db.scalars(
            select(EventLink).where(
                EventLink.source_event_id.in_(event_ids),
                EventLink.target_event_id.in_(event_ids),
            )
        ).all()
        for link in links:
            edges.append({
                "id": f"link:{link.id}",
                "source": f"event:{link.source_event_id}",
                "target": f"event:{link.target_event_id}",
                "edge_type": "event_link",
                "relation_type": link.relation_type,
                "label": link.relation_type,
                "reasoning": link.reasoning,
                "uncertainties": link.uncertainties or [],
            })
            explicit_count += 1

    # Historical context recall links recorded inside input_snapshot
    prior_count = 0
    seen_prior_pairs: set[tuple[str, str]] = set()
    for ev in events:
        snap = ev.input_snapshot if isinstance(ev.input_snapshot, dict) else {}
        for prior in snap.get("prior_events_context") or []:
            pid_str = prior.get("event_id") if isinstance(prior, dict) else None
            if not pid_str:
                continue
            try:
                pid = UUID(pid_str)
            except ValueError:
                continue
            if pid in event_id_set and pid != ev.id:
                pair = (str(pid), str(ev.id))
                if pair not in seen_prior_pairs:
                    seen_prior_pairs.add(pair)
                    terms = prior.get("matched_terms") or []
                    edges.append({
                        "id": f"prior:{pid}->{ev.id}",
                        "source": f"event:{pid}",
                        "target": f"event:{ev.id}",
                        "edge_type": "prior_context",
                        "label": f"历史关联（{', '.join(terms[:2])}）" if terms else "历史关联",
                    })
                    prior_count += 1

    return {
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "event_count": len(events),
            "entity_hub_count": hub_count,
            "explicit_link_count": explicit_count,
            "prior_link_count": prior_count,
        },
    }
