from collections import Counter
from graphlib import CycleError, TopologicalSorter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.evidence import citation_kind, evidence_candidates
from app.models import (
    Entity,
    Event,
    EventChange,
    ImpactDetail,
    ImpactRelation,
    impact_change_links,
    impact_parent_links,
)
from app.schemas import ImpactGraphOut, ImpactPath

VERSION = "event-impact-v1"
NO_CITATION = "没有可定位的直接引文，后果仅供推演。"
NO_ENTITY = "原分析未能唯一识别受影响主体，保留原始标签。"
INFERRED_PARENT = "上游关系是待验证的推断或假设。"
NO_CAUSAL_PROOF = "引用仅定位材料，影响链的因果解释尚未验证。"


def normalize(text: str) -> str:
    return " ".join(text.split()).casefold()


def evidence_url_map(event: Event) -> dict:
    snapshot = event.input_snapshot
    if event.analysis_dossier_id:
        candidates = {(row["news_item_id"], row["url"], row["text"]): citation_kind(row, snapshot)
                      for row in evidence_candidates(snapshot)}
        return {item.position: item for item in event.evidence
                if candidates.get((str(item.news_item_id), item.url, item.quote)) == item.kind}
    return {
        item.position: item for item in event.evidence
        if item.news_item_id == event.news_item_id and item.url == snapshot.get("url") and item.quote
        and any(item.quote in snapshot.get(field, "") for field in ("title", "summary", "page_excerpt"))
    }


def reject(code: str, message: str) -> None:
    raise AppError(code, message, 502)


def save_impact_graph(
    db: Session, event: Event, changes: list[EventChange], impacts: list[ImpactRelation],
    paths: list[ImpactPath] | None, uncertainties: list[str],
) -> None:
    """Persist stable graph links in the caller's event transaction."""
    evidence = evidence_url_map(event)
    if paths is not None and len(paths) != len(impacts):
        reject("IMPACT_GRAPH_INVALID_REFERENCE", "每条影响需要一条结构路径。")
    keys = [(normalize(impact.target), normalize(impact.description)) for impact in impacts]
    duplicates = Counter(keys)
    if paths is not None and any(count > 1 for count in duplicates.values()):
        reject("IMPACT_GRAPH_DUPLICATE", "存在重复影响，请用同一影响关联多个变化。")

    entity_matches: dict[str, list[Entity]] = {}
    for entity in event.entities:
        entity_matches.setdefault(normalize(entity.name), []).append(entity)

    parents: dict[int, list[int]] = {}
    direct_changes: dict[int, list[EventChange]] = {}
    details = []
    seen = set()
    for index, impact in enumerate(impacts):
        path = paths[index] if paths is not None else None
        refs = set(impact.evidence_indices)
        if path and (not refs.issubset(evidence) or any(
            change_refs >= len(changes) for change_refs in path.change_indices
        ) or any(parent >= len(impacts) for parent in path.parent_indices)):
            reject("IMPACT_GRAPH_INVALID_REFERENCE", "影响路径引用了不存在的变化、上游关系或原始证据。")
        if keys[index] in seen:
            # Historical duplicates stay in the original analysis, but add no duplicate graph node.
            continue
        seen.add(keys[index])
        matches = entity_matches.get(normalize(impact.target), [])
        entity = matches[0] if len(matches) == 1 else None
        if path and entity is None:
            reject("IMPACT_GRAPH_TARGET_NOT_FOUND", "影响对象必须对应本事件中唯一的主体。")
        parents[index] = path.parent_indices if path else []
        if path:
            if not all(set(changes[ref].evidence_indices).issubset(evidence) for ref in path.change_indices):
                reject("IMPACT_GRAPH_INVALID_REFERENCE", "关键变化引用了无法定位的原始证据。")
            direct_changes[index] = [changes[ref] for ref in path.change_indices]
            origin, reasoning = "structured", path.reasoning
        else:
            direct_changes[index] = [change for change in changes if refs.intersection(change.evidence_indices, evidence)]
            if direct_changes[index]:
                origin, reasoning = "shared_evidence", "影响和变化引用了同一段原始材料，关联依据为共同引用。"
            else:
                origin, reasoning = "unlinked", "原分析没有明确的变化起点或共同引用。"
        notes = [*(path.uncertainties if path else uncertainties), NO_CAUSAL_PROOF]
        if not refs or not refs.issubset(evidence):
            notes.append(NO_CITATION)
        if entity is None:
            notes.append(NO_ENTITY)
        if parents[index]:
            notes.append(INFERRED_PARENT)
        details.append(ImpactDetail(impact_id=impact.id, target_entity_id=entity.id if entity else None,
                                    reasoning=reasoning, uncertainties=list(dict.fromkeys(notes)),
                                    analysis_version=VERSION, origin=origin))
    try:
        order = list(TopologicalSorter(parents).static_order())
    except CycleError:
        reject("IMPACT_GRAPH_CYCLE", "影响关系存在循环引用，分析未保存。")

    db.add_all(details)
    db.flush()
    change_rows = []
    parent_rows = []
    roots = {}
    for index in order:
        origin_ids = {change.id for change in direct_changes[index]}
        for parent in parents[index]:
            origin_ids.update(roots[parent])
            parent_rows.append({"impact_id": impacts[index].id, "parent_id": impacts[parent].id})
        roots[index] = origin_ids
        change_rows.extend({"impact_id": impacts[index].id, "change_id": item} for item in sorted(origin_ids))
    if change_rows:
        db.execute(impact_change_links.insert(), change_rows)
    if parent_rows:
        db.execute(impact_parent_links.insert(), parent_rows)


def build_existing_impacts(db: Session, event: Event) -> None:
    """Materialize saved legacy impacts once, without using a model or changing the source event."""
    db.scalar(select(Event.id).where(Event.id == event.id).with_for_update())
    if db.scalar(select(ImpactDetail.impact_id).join(ImpactRelation).where(ImpactRelation.event_id == event.id).limit(1)):
        return
    impacts = list(db.scalars(select(ImpactRelation).where(ImpactRelation.event_id == event.id)
                              .order_by(ImpactRelation.created_at, ImpactRelation.id)))
    changes = list(db.scalars(select(EventChange).where(EventChange.event_id == event.id)))
    save_impact_graph(db, event, changes, impacts, None, event.analysis_json.get("uncertainties", []))


def read_impact_graph(db: Session, event: Event) -> ImpactGraphOut:
    evidence = evidence_url_map(event)
    changes = list(db.scalars(select(EventChange).where(EventChange.event_id == event.id)
                               .order_by(EventChange.created_at, EventChange.id)))
    rows = list(db.execute(select(ImpactRelation, ImpactDetail).join(ImpactDetail)
                           .where(ImpactRelation.event_id == event.id)))
    impact_ids = [impact.id for impact, _ in rows]
    change_ids = {change.id for change in changes}
    sources = {item: [] for item in impact_ids}
    parents = {item: [] for item in impact_ids}
    if impact_ids:
        for impact_id, change_id in db.execute(select(impact_change_links).where(
            impact_change_links.c.impact_id.in_(impact_ids)
        ).order_by(impact_change_links.c.change_id)):
            if change_id in change_ids:
                sources[impact_id].append(change_id)
        for impact_id, parent_id in db.execute(select(impact_parent_links).where(
            impact_parent_links.c.impact_id.in_(impact_ids)
        ).order_by(impact_parent_links.c.parent_id)):
            if parent_id in parents:
                parents[impact_id].append(parent_id)
    by_id = {impact.id: (impact, detail) for impact, detail in rows}
    order = TopologicalSorter({item: parents[item] for item in sorted(parents)}).static_order()

    def cited_ids(indices):
        return [evidence[index].id for index in dict.fromkeys(indices) if index in evidence]

    return ImpactGraphOut(
        event_id=event.id, event_title=event.title, is_demo=event.is_demo, prompt_version=event.prompt_version,
        world=event.world,
        can_build=not rows and db.scalar(select(ImpactRelation.id).where(ImpactRelation.event_id == event.id).limit(1)) is not None,
        changes=[{"id": item.id, "description": item.description, "kind": item.kind,
                  "evidence_ids": cited_ids(item.evidence_indices)} for item in changes],
        entities=[{"id": item.id, "name": item.name, "entity_type": item.entity_type}
                  for item in sorted(event.entities, key=lambda entity: (entity.name, entity.id))],
        evidence=[{"id": item.id, "position": item.position, "url": item.url, "quote": item.quote,
                   "kind": item.kind, "source_kind": item.source_kind, "verification_status": item.verification_status}
                  for item in evidence.values()],
        impacts=[{"id": impact.id, "target": impact.target, "target_entity_id": detail.target_entity_id,
                  "change_ids": sources[impact.id], "parent_ids": parents[impact.id],
                  "level": "indirect" if parents[impact.id] else "direct" if sources[impact.id] else "unlinked",
                  "description": impact.description, "reasoning": detail.reasoning, "direction": impact.direction,
                  "kind": impact.kind, "evidence_ids": cited_ids(impact.evidence_indices),
                  "uncertainties": detail.uncertainties, "origin": detail.origin,
                  "analysis_version": detail.analysis_version, "created_at": detail.created_at,
                  "world": {**detail.world, "related_event_id": impact.target_event_id} if detail.world else None}
                 for impact, detail in (by_id[item] for item in order)],
    )
