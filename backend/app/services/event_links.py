from datetime import date, timezone
from graphlib import CycleError, TopologicalSorter
from uuid import UUID

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from app.errors import AppError
from app.event_link_models import EventLink
from app.event_link_schemas import EventLinkCreate, EventLinkOut, LinkEndpoint
from app.models import Entity, Event, EventChange, ImpactDetail, ImpactRelation, impact_change_links
from app.services.impacts import evidence_url_map, normalize, read_impact_graph
from app.world_schemas import DOMAINS

VERSION = "event-link-v2.1"


def published_on(event: Event) -> date | None:
    if event.world:
        return date.fromisoformat(event.world["published_on"])
    published = event.news.published_at
    return published.astimezone(timezone.utc).date() if published else None


def citations(event: Event, ids):
    records = {item.id: item for item in evidence_url_map(event).values()}
    wanted = {UUID(str(value)) for value in ids}
    if wanted - records.keys():
        raise AppError("EVENT_LINK_BAD_EVIDENCE", "关联的两端需要各自可在原始材料中定位的引文。", 422)
    return [item for item in records.values() if item.id in wanted]


def endpoint(event: Event, ids) -> LinkEndpoint:
    return LinkEndpoint(
        id=event.id, title=event.title, domains=event.world["domains"] if event.world else [event.domain],
        published_on=published_on(event),
        evidence=[{"id": item.id, "position": item.position, "quote": item.quote, "url": item.url,
                   "kind": item.kind, "verification_status": item.verification_status} for item in citations(event, ids)],
    )


def present_link(db: Session, link: EventLink) -> EventLinkOut:
    source, target = db.get(Event, link.source_event_id), db.get(Event, link.target_event_id)
    entity = db.get(Entity, link.shared_entity_id) if link.shared_entity_id else None
    verification = "test_case" if source.is_demo else "inference" if link.relation_type == "possible_influence" else "metadata_checked"
    return EventLinkOut(
        id=link.id, relation_type=link.relation_type,
        source=endpoint(source, link.source_evidence_ids), target=endpoint(target, link.target_evidence_ids),
        shared_entity_id=link.shared_entity_id, shared_entity_name=entity.name if entity else None,
        supporting_impact_id=link.supporting_impact_id, target_change_id=link.target_change_id,
        reasoning=link.reasoning, uncertainties=link.uncertainties, verification_status=verification,
        created_at=link.created_at.astimezone(timezone.utc), analysis_version=link.analysis_version,
    )


def list_event_links(db: Session, event: Event) -> list[EventLinkOut]:
    rows = db.scalars(select(EventLink).where(or_(EventLink.source_event_id == event.id, EventLink.target_event_id == event.id))
                      .order_by(EventLink.created_at, EventLink.id))
    return [present_link(db, row) for row in rows]


def graph_with_links(db: Session, event: Event):
    graph = read_impact_graph(db, event)
    return graph.model_copy(update={"event_links": list_event_links(db, event)})


def validate_direction(db: Session, source: Event, target: Event, relation_type: str) -> None:
    nodes = {source.id: {target.id}}
    for left, right in db.execute(select(EventLink.source_event_id, EventLink.target_event_id)
                                  .where(EventLink.relation_type != "shared_subject")):
        nodes.setdefault(left, set()).add(right)
    try:
        TopologicalSorter(nodes).prepare()
    except CycleError as exc:
        raise AppError("EVENT_LINK_CYCLE", "此关联会让事件先后或影响路径形成循环。", 409) from exc
    left, right = published_on(source), published_on(target)
    if relation_type == "precedes" and (not left or not right or left >= right):
        raise AppError("EVENT_LINK_ORDER", "时间先后需要两端明确且不同的公布日期，来源事件须先公布。", 422)
    if relation_type == "possible_influence" and left and right and left > right:
        raise AppError("EVENT_LINK_ORDER", "有公布日期时，影响路径的来源事件须先于或同日于目标事件。", 422)


def validate_support(db: Session, source: Event, target: Event, inputs: EventLinkCreate, left_refs, right_refs):
    if inputs.relation_type == "shared_subject":
        entity = next((item for item in source.entities if item.id == inputs.shared_entity_id), None)
        if (inputs.supporting_impact_id or inputs.target_change_id or entity is None or entity not in target.entities
                or not all(any(normalize(entity.name) in normalize(item.quote) for item in refs) for refs in (left_refs, right_refs))):
            raise AppError("EVENT_LINK_ENTITY", "共享主体须是两端共同绑定的主体，且名称在两端所选引文中可定位。", 422)
        return
    if inputs.shared_entity_id or (inputs.relation_type == "precedes" and (inputs.supporting_impact_id or inputs.target_change_id)):
        raise AppError("EVENT_LINK_FIELDS", "所选关系类型与主体或影响路径字段不匹配。", 422)
    if inputs.relation_type != "possible_influence":
        return
    impact = db.get(ImpactRelation, inputs.supporting_impact_id) if inputs.supporting_impact_id else None
    detail = db.get(ImpactDetail, impact.id) if impact else None
    if (not detail or impact.event_id != source.id or impact.target_event_id not in (None, target.id)
            or not {item.position for item in left_refs}.intersection(impact.evidence_indices)
            or not db.scalar(select(impact_change_links.c.change_id).where(impact_change_links.c.impact_id == impact.id).limit(1))):
        raise AppError("EVENT_LINK_IMPACT", "影响推断需要来源事件中一条有起点、且与所选引文重合的影响路径。", 422)
    if inputs.target_change_id:
        change = db.get(EventChange, inputs.target_change_id)
        if (not change or change.event_id != target.id
                or not {item.position for item in right_refs}.intersection(change.evidence_indices)):
            raise AppError("EVENT_LINK_CHANGE", "目标变化须属于目标事件，且与所选引文重合。", 422)


def create_event_link(db: Session, source: Event, inputs: EventLinkCreate) -> tuple[EventLinkOut, bool]:
    target = db.get(Event, inputs.target_event_id)
    if not target or target.domain not in DOMAINS:
        raise AppError("EVENT_NOT_FOUND", "找不到目标事件。", 404)
    if source.id == target.id:
        raise AppError("EVENT_LINK_SELF", "请关联两个不同的事件。", 422)
    if source.is_demo != target.is_demo:
        raise AppError("EVENT_LINK_TEST_MIX", "测试案例须与同样标记为测试的事件关联。", 422)

    left_ids, right_ids = inputs.source_evidence_ids, inputs.target_evidence_ids
    if inputs.relation_type == "shared_subject" and source.id > target.id:
        source, target, left_ids, right_ids = target, source, right_ids, left_ids
    left_refs, right_refs = citations(source, left_ids), citations(target, right_ids)
    if len(left_refs) != len(left_ids) or len(right_refs) != len(right_ids):
        raise AppError("EVENT_LINK_BAD_EVIDENCE", "同一端的证据编号不可重复。", 422)

    db.execute(text("SELECT pg_advisory_xact_lock(710021)"))
    pair = {"source_event_id": source.id, "target_event_id": target.id, "relation_type": inputs.relation_type}
    values = {"source_evidence_ids": sorted(map(str, left_ids)), "target_evidence_ids": sorted(map(str, right_ids)),
              **inputs.model_dump(exclude={"source_evidence_ids", "target_evidence_ids", "target_event_id", "relation_type"})}
    existing = db.scalar(select(EventLink).filter_by(**pair))
    if existing:
        if any(getattr(existing, field) != value for field, value in values.items()):
            raise AppError("EVENT_LINK_DUPLICATE", "这两个事件已有此类关联，原有记录保持原样。", 409)
        return present_link(db, existing), False

    validate_support(db, source, target, inputs, left_refs, right_refs)
    if inputs.relation_type != "shared_subject":
        validate_direction(db, source, target, inputs.relation_type)
    row = EventLink(**pair, **values, analysis_version=VERSION)
    db.add(row)
    db.flush()
    return present_link(db, row), True
