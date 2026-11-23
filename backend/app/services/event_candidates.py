import re
from dataclasses import dataclass
from datetime import timezone
from uuid import UUID

from sqlalchemy import or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from app.errors import AppError
from app.event_candidate_models import EventLinkCandidate
from app.event_candidate_schemas import (
    CandidateOut,
    CandidateReview,
    CandidateSnapshot,
    MatchSignal,
    ReviewRecord,
)
from app.event_link_schemas import EventLinkCreate
from app.models import Event, ImpactDetail, ImpactRelation, utcnow
from app.services.event_links import create_event_link, endpoint, published_on
from app.services.impacts import evidence_url_map, normalize
from app.world_schemas import DOMAINS

VERSION = "event-discovery-v2.2.1"
MAX_DAYS = 180
TOPICS = {
    "芯片与半导体": (r"\b(chips?|semiconductors?)\b", "芯片", "半导体"),
    "生成式 AI": (r"\bgenerative ai\b", "生成式人工智能", "生成式 ai"),
    "算力基础设施": (r"\b(ai factories|supercomputing|data cent(?:er|re)s?)\b", "算力", "数据中心"),
    "货币政策": (r"\b(interest rates?|monetary policy)\b", "利率", "货币政策"),
    "出口管制": (r"\bexport controls?\b", "出口管制"),
}
URLS = re.compile(r"https?://[^\s<>\"']+")


@dataclass
class Profile:
    event: Event
    grounded: dict
    subjects: dict
    topics: set[str]
    urls: set[str]
    impacts: list[ImpactRelation]


def profile(event: Event, impacts: list[ImpactRelation]) -> Profile:
    content = "\n".join(event.input_snapshot.get(field, "") for field in ("title", "summary"))
    return Profile(
        event, evidence_url_map(event), {item.id: item for item in event.entities},
        {name for name, terms in TOPICS.items() if any(re.search(term, content, re.IGNORECASE) for term in terms)},
        {match.rstrip(".,);]。；，/") for match in URLS.findall(content)}, impacts,
    )


def match_profiles(left: Profile, right: Profile):
    signals = []
    shared = left.subjects.keys() & right.subjects.keys()
    if shared:
        signals.append(MatchSignal(kind="shared_entity", values=sorted({left.subjects[key].name for key in shared})))
    by_label = {(normalize(item.name), item.entity_type): item.name for item in left.subjects.values() if item.id not in shared}
    related = {by_label[key] for item in right.subjects.values() if item.id not in shared
               and (key := (normalize(item.name), item.entity_type)) in by_label}
    if related:
        signals.append(MatchSignal(kind="related_entity", values=sorted(related)))
    topics = left.topics & right.topics
    if topics:
        signals.append(MatchSignal(kind="topic", values=sorted(topics)))
    references = {other.event.news.url for side, other in ((left, right), (right, left))
                  if other.event.news.url.rstrip("/") in side.urls and side.event.news.url != other.event.news.url}
    if references:
        signals.append(MatchSignal(kind="source_reference", values=sorted(references)))
    common_targets = {normalize(item.target) for item in left.impacts} & {normalize(item.target) for item in right.impacts}
    if common_targets:
        signals.append(MatchSignal(kind="impact_object", values=sorted(common_targets)))
    paths = [(side, other, impact) for side, other in ((left, right), (right, left)) for impact in side.impacts
             if impact.target_event_id == other.event.id]
    if paths:
        signals.append(MatchSignal(kind="recorded_path", values=sorted(str(impact.id) for _, _, impact in paths)))
    return signals, shared, references, paths


def propose(left: Profile, right: Profile, shared, references, paths, gap):
    for side, other, impact in paths:
        first, second = published_on(side.event), published_on(other.event)
        refs = [item.id for index, item in side.grounded.items() if index in impact.evidence_indices]
        if first and second and first <= second and refs and other.grounded:
            return side, other, "possible_influence", {"supporting_impact_id": impact.id, "source_evidence_ids": refs}
    for entity_id in sorted(shared):
        name = normalize(left.subjects[entity_id].name)
        a = [item.id for item in left.grounded.values() if name in normalize(item.quote)]
        b = [item.id for item in right.grounded.values() if name in normalize(item.quote)]
        if a and b:
            return left, right, "shared_subject", {"shared_entity_id": entity_id, "source_evidence_ids": a, "target_evidence_ids": b}
    if (shared or references) and gap and gap <= MAX_DAYS and left.grounded and right.grounded:
        if published_on(left.event) > published_on(right.event):
            left, right = right, left
        return left, right, "precedes", {}
    return left, right, "related_context", {}


def make_candidate(left: Profile, right: Profile) -> dict | None:
    if left.event.id > right.event.id:
        left, right = right, left
    signals, shared, references, paths = match_profiles(left, right)
    if not signals:
        return None
    a, b = published_on(left.event), published_on(right.event)
    gap = abs((a - b).days) if a and b else None
    if gap is not None:
        order = [a, b] if a <= b else [b, a]
        signals.append(MatchSignal(kind="time", values=[date.isoformat() for date in order]))
    key = f"{left.event.id}:{right.event.id}"
    left, right, kind, fields = propose(left, right, shared, references, paths, gap)
    source_ids = fields.pop("source_evidence_ids", [item.id for item in left.grounded.values()])[:12]
    target_ids = fields.pop("target_evidence_ids", [item.id for item in right.grounded.values()])[:12]
    proposal = EventLinkCreate(
        target_event_id=right.event.id, relation_type=kind,
        source_evidence_ids=source_ids, target_evidence_ids=target_ids,
        reasoning="规则发现后由人工核对候选及两端引文。",
        uncertainties=["此关联不表示已经证实因果。"], **fields,
    ) if kind != "related_context" else None
    snapshot = CandidateSnapshot(source=endpoint(left.event, source_ids), target=endpoint(right.event, target_ids),
                                 source_url=left.event.news.url, target_url=right.event.news.url, signals=signals,
                                 days_apart=gap, proposal=proposal)
    return {"pair_key": key, "source_event_id": left.event.id, "target_event_id": right.event.id,
            "relation_type": kind, "status": "pending" if proposal else "insufficient_evidence",
            "rule_version": VERSION, "snapshot": snapshot.model_dump(mode="json"), "reviews": []}


def discover_candidates(db: Session, event: Event) -> None:
    # Serialize concurrent imports so a later transaction sees the earlier event.
    db.execute(text("SELECT pg_advisory_xact_lock(710022)"))
    impacts = {}
    for impact in db.scalars(select(ImpactRelation).join(ImpactDetail).join(Event, Event.id == ImpactRelation.event_id)
                             .where(Event.is_demo == event.is_demo, Event.domain.in_(DOMAINS)).order_by(ImpactRelation.id)):
        impacts.setdefault(impact.event_id, []).append(impact)
    current = profile(event, impacts.get(event.id, []))
    query = select(Event).where(Event.id != event.id, Event.is_demo == event.is_demo, Event.domain.in_(DOMAINS)).options(
        selectinload(Event.news), selectinload(Event.entities), selectinload(Event.evidence),
    ).execution_options(yield_per=100)
    for batch in db.scalars(query).partitions():
        candidates = [row for other in batch if (row := make_candidate(current, profile(other, impacts.get(other.id, []))))]
        if candidates:
            db.execute(insert(EventLinkCandidate).values(candidates).on_conflict_do_nothing(constraint="uq_candidate_pair_kind"))


def present(row: EventLinkCandidate) -> CandidateOut:
    return CandidateOut(**row.snapshot, id=row.id, relation_type=row.relation_type, status=row.status,
                        rule_version=row.rule_version, event_link_id=row.event_link_id, reviews=row.reviews,
                        created_at=row.created_at.astimezone(timezone.utc))


def for_event(event_id: UUID):
    return select(EventLinkCandidate).where(or_(EventLinkCandidate.source_event_id == event_id,
                                               EventLinkCandidate.target_event_id == event_id))


def list_candidates(db: Session, event: Event, limit: int, offset: int):
    return [present(row) for row in db.scalars(for_event(event.id).order_by(
        EventLinkCandidate.created_at.desc(), EventLinkCandidate.id,
    ).limit(limit).offset(offset))]


def review_candidate(db: Session, event: Event, candidate_id: UUID, review: CandidateReview) -> CandidateOut:
    row = db.scalar(for_event(event.id).where(EventLinkCandidate.id == candidate_id).with_for_update())
    if row is None:
        raise AppError("CANDIDATE_NOT_FOUND", "未找到此事件的候选关联。", 404)
    if len(row.reviews) != review.expected_reviews or row.status in ("accepted", "rejected"):
        raise AppError("CANDIDATE_STALE_REVIEW", "候选已更新，请刷新后查看审核记录。", 409)
    if review.decision == "accepted":
        proposal = CandidateSnapshot.model_validate(row.snapshot).proposal
        if proposal is None or row.status != "pending":
            raise AppError("CANDIDATE_EVIDENCE_REQUIRED", "证据不足的候选暂不可接受。", 422)
        link, _ = create_event_link(db, db.get(Event, row.source_event_id), proposal.model_copy(update={"reasoning": review.note}))
        row.event_link_id = link.id
    entry = ReviewRecord(decision=review.decision, reviewer=review.reviewer, note=review.note, reviewed_at=utcnow())
    row.reviews = [*row.reviews, entry.model_dump(mode="json")]
    row.status = review.decision
    db.flush()
    return present(row)
