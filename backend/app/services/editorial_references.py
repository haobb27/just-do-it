"""Import references a reviewer read at the publisher. Performs no network requests."""
from datetime import date, datetime, time, timezone
from hashlib import sha256
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from app.errors import AppError
from app.global_sources import INDUSTRY_SOURCES, catalog_article_url, catalog_source
from app.models import NewsItem, Source, utcnow
from app.services.provenance import canonical_url, material_from_item, observe_material


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    title: str = Field(min_length=1, max_length=500)
    url: str = Field(max_length=2000)
    published: datetime | date
    checked_on: date

    @field_validator("published", mode="before")
    @classmethod
    def preserve_date_precision(cls, value):
        if isinstance(value, str) and len(value) == 10:
            return date.fromisoformat(value)
        return value


def seed_industry(db):
    for entry in INDUSTRY_SOURCES:
        db.execute(insert(Source).values(**entry.definition()).on_conflict_do_nothing(index_elements=[Source.name]))
    db.commit()


def reference(db, entry: Reference):
    key = canonical_url(entry.url)
    if key is None or urlsplit(entry.url).scheme != "https":
        raise AppError("EDITORIAL_URL", "参考资料必须链接到已登记的 HTTPS 原文。", 422)
    source = db.scalar(select(Source).where(Source.name == entry.source))
    policy = catalog_source(source) if source else None
    legacy_official = bool(source and source.name == "OpenAI News" and source.source_kind == "official"
                           and urlsplit(key).hostname == "openai.com" and urlsplit(key).path.startswith("/index/"))
    if (policy not in INDUSTRY_SOURCES or not catalog_article_url(policy, key)) and not legacy_official:
        raise AppError("EDITORIAL_SOURCE", "来源或链接不在评估后的科技参考目录中。", 422)
    if entry.checked_on > utcnow().date():
        raise AppError("EDITORIAL_CHECKED_ON", "核验日期不可晚于当前日期。", 422)
    if isinstance(entry.published, datetime):
        if entry.published.utcoffset() is None:
            raise AppError("EDITORIAL_TIMESTAMP", "精确发布时间须带时区。", 422)
        precision, published = "timestamp", entry.published
    else:
        # A date is indexed at UTC midnight, but every reader labels day precision.
        precision, published = "day", datetime.combine(entry.published, time.min, timezone.utc)
    if published.date() > entry.checked_on:
        raise AppError("EDITORIAL_TIMESTAMP", "发布时间不可晚于核验日期。", 422)
    db.execute(text("SELECT pg_advisory_xact_lock(710025)"))
    # These publisher archives have been verified to serve both slash forms.
    identity = key.rstrip("/")
    existing = next((row for row in db.scalars(select(NewsItem).where(NewsItem.source_id == source.id)
                                               .order_by(NewsItem.fetched_at, NewsItem.id))
                     if (canonical_url(row.url) or "").rstrip("/") == identity), None)
    if existing is not None:
        return existing, False
    news = NewsItem(
        source=source, external_id=sha256(key.encode()).hexdigest(), title=entry.title, summary="", url=key,
        published_at=published, official_url=key if source.source_kind == "official" else None,
        source_category=policy.category if policy else "technology_announcement", domain="ai",
    )
    db.add(news)
    db.flush()
    row, _ = observe_material(db, news, "feed", material_from_item(news), utcnow(), compare_body=False)
    row.payload = dict(row.payload, editorial_reference=dict(checked_on=entry.checked_on.isoformat(),
                                                              publication_precision=precision))
    return news, True
