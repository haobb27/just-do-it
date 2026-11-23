from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import Date, String, cast, func, literal, or_, select
from sqlalchemy.orm import joinedload, selectinload

from app.errors import AppError
from app.event_candidate_models import EventLinkCandidate
from app.event_link_models import EventLink
from app.models import Entity, Event, NewsItem, Source
from app.schemas import EventOut
from app.translation_models import TranslationCache
from app.world_schemas import DOMAINS, Domain, RegionCode

ReviewStatus = Literal["pending", "accepted", "rejected", "insufficient_evidence"]


class Filters(BaseModel):
    domain: Domain | None = None
    region: RegionCode | None = None
    date_from: date | None = None
    date_to: date | None = None
    source_id: UUID | None = None
    review_status: ReviewStatus | None = None
    q: str = Field("", max_length=200)
    sort: Literal["importance", "recent"] = "importance"
    offset: int = Field(0, ge=0)
    limit: int = Field(20, ge=1, le=100)


class WorkbenchItem(EventOut):
    subjects: list[str]
    evidence_status: Literal["demo", "official_source", "unverified", "missing"]
    confirmed_links: int
    review_statuses: list[ReviewStatus]


class WorkbenchPage(BaseModel):
    items: list[WorkbenchItem]
    total: int
    limit: int
    offset: int


class SourceOption(BaseModel):
    id: UUID
    name: str


class WorkbenchOptions(BaseModel):
    sources: list[SourceOption]
    regions: list[str]


def associated(model):
    return or_(model.source_event_id == Event.id, model.target_event_id == Event.id)


def translation_matches(term: str):
    # Same canonical JSON representation as news_task(), so stale cached versions cannot match.
    raw = (
        literal('{"summary_zh": ') + func.to_json(NewsItem.summary).cast(String)
        + literal(', "title_zh": ') + func.to_json(NewsItem.title).cast(String) + literal("}")
    )
    digest = func.encode(func.sha256(func.convert_to(raw, "UTF8")), "hex")
    return select(TranslationCache.key).where(
        TranslationCache.news_id == NewsItem.id,
        TranslationCache.source_hash == digest,
        TranslationCache.status == "translated",
        or_(*(TranslationCache.content[field].as_string().icontains(term, autoescape=True)
              for field in ("title_zh", "summary_zh"))),
    ).exists()


def workbench_rows(db, filters: Filters):
    if filters.date_from and filters.date_to and filters.date_from > filters.date_to:
        raise AppError("WORLD_DATE_RANGE", "开始日期须早于或等于结束日期。", 422)
    conditions = [Event.domain.in_(DOMAINS)]
    event_date = func.coalesce(
        cast(Event.world["occurred_on"].as_string(), Date),
        cast(Event.world["published_on"].as_string(), Date),
        cast(func.timezone("UTC", NewsItem.published_at), Date),
    )
    if filters.domain:
        domains = [filters.domain, "technology_policy"] if filters.domain == "policy_regulation" else [filters.domain]
        conditions.append(or_(Event.domain.in_(domains), *(Event.world["domains"].contains([domain]) for domain in domains)))
    if filters.region:
        conditions.append(Event.world["regions"].contains([filters.region]))
    if filters.date_from:
        conditions.append(event_date >= filters.date_from)
    if filters.date_to:
        conditions.append(event_date <= filters.date_to)
    if filters.source_id:
        conditions.append(NewsItem.source_id == filters.source_id)
    if filters.review_status:
        reviewed = select(EventLinkCandidate.id).where(associated(EventLinkCandidate),
                                                       EventLinkCandidate.status == filters.review_status).exists()
        if filters.review_status == "accepted":
            reviewed = or_(reviewed, select(EventLink.id).where(associated(EventLink)).exists())
        conditions.append(reviewed)
    for term in filters.q.split():
        fields = (Event.title, Event.summary, NewsItem.title, NewsItem.summary, Event.world["keywords"].as_string())
        conditions.append(or_(
            *(field.icontains(term, autoescape=True) for field in fields),
            Event.entities.any(Entity.name.icontains(term, autoescape=True)),
            translation_matches(term),
        ))
    count = select(func.count()).select_from(EventLink).where(associated(EventLink)).scalar_subquery()
    statuses = select(func.array_agg(func.distinct(EventLinkCandidate.status))).where(
        associated(EventLinkCandidate)
    ).scalar_subquery()
    base = select(Event).select_from(Event).join(NewsItem).where(*conditions)
    total = db.scalar(base.with_only_columns(func.count()))
    order = [event_date.desc().nulls_last(), Event.id]
    if filters.sort == "importance":
        order.insert(0, Event.world["importance"].as_integer().desc().nulls_last())
    rows = db.execute(base.add_columns(count, statuses).options(
        joinedload(Event.news).joinedload(NewsItem.source),
        selectinload(Event.entities), selectinload(Event.evidence),
    ).order_by(*order).offset(filters.offset).limit(filters.limit)).all()
    return rows, total


def workbench_options(db):
    sources = db.execute(select(Source.id, Source.name).join(NewsItem).join(Event)
                         .where(Event.domain.in_(DOMAINS)).distinct().order_by(Source.name, Source.id))
    region = func.jsonb_array_elements_text(Event.world["regions"])
    regions = db.scalars(select(region).where(Event.domain.in_(DOMAINS)).distinct().order_by(region))
    return WorkbenchOptions(sources=[SourceOption(id=id_, name=name) for id_, name in sources], regions=list(regions))


def workbench_item(event: EventOut, record: Event, count: int, statuses: list[str] | None):
    review = set(statuses or [])
    if count:
        review.add("accepted")
    evidence = "missing"
    if event.is_demo:
        evidence = "demo"
    elif record.evidence:
        evidence = "official_source" if event.news.verification_status == "official_source" else "unverified"
    return WorkbenchItem(
        **event.model_dump(), subjects=sorted({item.name for item in record.entities}),
        evidence_status=evidence, confirmed_links=count, review_statuses=sorted(review),
    )
