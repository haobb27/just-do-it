"""Human decisions are bound to the exact evidence, changes and upstream path reviewed."""
import hashlib
import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictBool, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.errors import AppError
from app.models import Event, ImpactReview, NewsItem
from app.provenance_models import NewsMaterialVersion
from app.schemas import StrictModel
from app.services.impacts import read_impact_graph

Decision = Literal["SUPPORTED", "PARTIALLY_SUPPORTED", "INSUFFICIENT_EVIDENCE", "CONTRADICTED", "PENDING_REVIEW"]


class ReviewInput(StrictModel):
    decision: Decision
    reviewer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    confirmed: StrictBool
    expected_version: int = Field(ge=0)
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


def review_event(db, event_id, *, lock=False):
    query = select(Event).where(Event.id == event_id)
    event = db.scalar(query.with_for_update() if lock else query)
    if event is None:
        raise AppError("EVENT_NOT_FOUND", "没有找到起始事件。", 404)
    return event


def insufficient(message):
    raise AppError("insufficient_evidence", message, 422)


def review_states(db, event):
    graph = read_impact_graph(db, event)
    evidence = {}
    originals = {item.id: item for item in event.evidence}
    metadata = event.input_snapshot.get("citation_metadata", [])
    news_ids = {row.news_item_id for row in originals.values()}
    articles = {news.id: news for news in db.scalars(
        select(NewsItem).options(joinedload(NewsItem.source)).where(NewsItem.id.in_(news_ids))
    )}
    current_materials = {}
    for news_id, kind, uid, fingerprint in db.execute(select(
        NewsMaterialVersion.news_id, NewsMaterialVersion.capture_kind, NewsMaterialVersion.id, NewsMaterialVersion.version_hash
    ).where(NewsMaterialVersion.news_id.in_(news_ids)).order_by(NewsMaterialVersion.sequence)):
        current_materials.setdefault(news_id, {})[kind] = [str(uid), fingerprint]
    for item in graph.evidence:
        row = originals[item.id]
        news = articles[row.news_item_id]
        latest = current_materials.get(news.id, {})
        evidence[item.id] = dict(item.model_dump(mode="json"), source=news.source.name,
                                 news_id=str(news.id), source_id=str(news.source_id), latest_materials=latest,
                                 citation=metadata[row.position] if row.position < len(metadata) else None)
    changes = {row.id: row.model_dump(mode="json") for row in graph.changes}
    impacts = {row.id: row for row in graph.impacts}
    latest_reviews = {}
    for rev in db.execute(select(ImpactReview.impact_id, ImpactReview.version, ImpactReview.fingerprint,
                                 ImpactReview.decision).where(ImpactReview.impact_id.in_(impacts)).order_by(ImpactReview.version)):
        latest_reviews[rev.impact_id] = rev
    states = {}
    for item in graph.impacts:
        ancestors = set(item.parent_ids)
        for parent in item.parent_ids:
            ancestors.update(states[parent]["ancestors"])
        chain = [row for row in graph.impacts if row.id in ancestors or row.id == item.id]
        roots = sorted({uid for row in chain for uid in row.change_ids})
        refs = {uid for row in chain for uid in row.evidence_ids}
        refs.update(UUID(uid) for root in roots for uid in changes[root]["evidence_ids"])
        snapshot = dict(event_id=str(event.id), event_title=event.title, impact_id=str(item.id),
                        path=[row.model_dump(mode="json", exclude={"created_at"}) for row in chain],
                        changes=[changes[uid] for uid in roots], evidence=[evidence[uid] for uid in sorted(refs)])
        fingerprint = hashlib.sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        rev = latest_reviews.get(item.id)
        current = rev is not None and rev.fingerprint == fingerprint
        status = rev.decision if current else "PENDING_REVIEW"
        eligible = bool(status == "SUPPORTED" and item.evidence_ids and all(states[p]["eligible"] for p in item.parent_ids))
        states[item.id] = dict(status=status, eligible=eligible, fingerprint=fingerprint,
                               version=rev.version if rev else 0, stale=bool(rev and not current),
                               snapshot=snapshot, ancestors=sorted(ancestors), own_evidence=bool(item.evidence_ids))
    return states


def get_state(states, impact_id):
    if impact_id not in states:
        raise AppError("IMPACT_NOT_FOUND", "当前事件没有这条路径。", 404)
    return states[impact_id]


def review_detail(db, event, impact_id):
    state = get_state(review_states(db, event), impact_id)
    history = db.scalars(select(ImpactReview).where(ImpactReview.impact_id == impact_id)
                         .order_by(ImpactReview.version.desc()))
    return {**state, "history": [dict(version=r.version, status=r.decision, reviewer=r.reviewer, reason=r.reason,
                                      reviewed_at=r.created_at, fingerprint=r.fingerprint, snapshot=r.snapshot)
                                 for r in history]}


def append_review(db, event_id, impact_id, body):
    event = review_event(db, event_id, lock=True)
    state = get_state(review_states(db, event), impact_id)
    if not body.confirmed:
        raise AppError("HUMAN_CONFIRMATION_REQUIRED", "请明确确认本次人工裁决。", 422)
    if state["version"] != body.expected_version or state["fingerprint"] != body.fingerprint:
        raise AppError("STALE_REVIEW", "资料或审核版本已有变化，请重新阅读并确认。", 409)
    if body.decision == "SUPPORTED" and not state["own_evidence"]:
        insufficient("这条影响缺少可定位原文，不能标为支持。")
    db.add(ImpactReview(impact_id=impact_id, version=state["version"] + 1, decision=body.decision,
                        reviewer=body.reviewer, reason=body.reason, fingerprint=body.fingerprint,
                        snapshot=state["snapshot"]))
    db.flush()
    return review_detail(db, event, impact_id)


def require_approved(db, event_id, impact_id):
    states = review_states(db, review_event(db, event_id, lock=True))
    state = get_state(states, impact_id)
    for uid in [*state["ancestors"], impact_id]:
        if states[uid]["status"] != "SUPPORTED" or not states[uid]["own_evidence"]:
            insufficient("当前路径或上游路径尚无针对现有证据的人工支持裁决。")
    return dict(impact_id=str(impact_id), fingerprint=state["fingerprint"], snapshot=state["snapshot"],
                versions={str(uid): states[uid]["version"] for uid in [*state["ancestors"], impact_id]})
