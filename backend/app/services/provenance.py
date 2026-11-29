import json
from datetime import timedelta
from hashlib import sha256
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.adapters.sources import SourceArticle
from app.global_sources import catalog_article_url, catalog_source
from app.models import NewsItem, Source, utcnow
from app.provenance_models import NewsDuplicate, NewsMaterialVersion, SourceFetchAttempt, SourceIdentity
from app.provenance_schemas import (
    DuplicateOut,
    FetchRate,
    IdentityOut,
    Material,
    MaterialHistoryOut,
    MaterialVersionOut,
    SourceHistoryOut,
)
from app.services.translations import language

TRACKERS = {"fbclid", "gclid", "mc_cid", "mc_eid"}


def content_digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def canonical_url(value: str) -> str | None:
    try:
        url = urlsplit(value)
        host, port = url.hostname, url.port
        if url.scheme not in {"http", "https"} or not host or url.username or url.password:
            return None
        netloc = f"[{host}]" if ":" in host else host
        if port is not None and port != (443 if url.scheme == "https" else 80):
            netloc += f":{port}"
        # Keep order and encoding of meaningful query parameters and preserve path case.
        query = "&".join(
            part for part in url.query.split("&")
            if not (key := unquote_plus(part.partition("=")[0]).lower()).startswith("utm_") and key not in TRACKERS
        )
        return urlunsplit((url.scheme, netloc, url.path or "/", query, ""))
    except ValueError:
        return None


def identity_kind(source: Source) -> str:
    if source.adapter_type == "gdelt_doc":
        return "index"
    return source.source_kind


def source_identity(db, source: Source) -> IdentityOut:
    identity = db.get(SourceIdentity, source.id)
    return IdentityOut(
        kind=identity_kind(source), trust_level=identity.trust_level if identity else "unassessed",
        verification_status=identity.verification_status if identity else "registered_only",
        verified_at=identity.verified_at if identity else None,
    )


def record_source_identity(db, source: Source, observed_at):
    # The built-in adapters enforce their endpoint allowlists. This records the channel,
    # not independent verification of the institution or of an article's claims.
    row = db.get(SourceIdentity, source.id)
    if row is None:
        row = SourceIdentity(source_id=source.id)
        db.add(row)
    row.kind = identity_kind(source)
    row.trust_level = "documented_channel"
    row.verification_status = "endpoint_matched"
    row.verified_at = observed_at


def material_from_item(news: NewsItem, article: SourceArticle | None = None) -> Material:
    src = news.source
    kind = identity_kind(src)
    raw = article or news
    policy = catalog_source(src)
    direct = kind in {"official", "publisher"} and (
        (policy and catalog_article_url(policy, raw.url)) or
        urlsplit(raw.url).hostname == urlsplit(src.website_url).hostname
        or raw.official_url == raw.url and src.adapter_type in {"github_releases", "govuk_search", "curated_official"}
    )
    title = (article.original_title if article else None) or raw.title
    summary = (article.original_summary if article else None) or raw.summary
    return Material(
        title=title, summary=summary, url=raw.url, source_kind=kind,
        publisher=src.name if direct else None,
        publisher_url=raw.url if direct else raw.official_url if kind == "repost" else None,
        repost_url=raw.url if kind == "repost" else None,
        index_source=src.name if kind in {"index", "aggregator"} or src.adapter_type in {"govuk_search", "govuk_global"} else None,
        official_link_status="declared" if kind == "official" and (direct or raw.official_url) else "unverified",
        status="feed_metadata" if article else "legacy_unverified",
        published_at=raw.published_at, updated_at=raw.source_updated_at,
        language=((article.content_language or "")[:35] or None if article else None) or language(f"{title} {summary}"),
        raw_hash=article.original_digest if article else None,
    )


def observe_material(db, news: NewsItem, capture_kind: str, material: Material, observed_at, *, compare_body=True):
    canonical = canonical_url(material.publisher_url or material.url)
    body = material.body_excerpt if capture_kind == "page" else material.summary
    body_hash = content_digest(" ".join(body.split())) if compare_body and body and body.strip() else None
    payload = material.model_dump(mode="json")
    fingerprint = content_digest(json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")))
    previous = db.scalar(select(NewsMaterialVersion).where(
        NewsMaterialVersion.news_id == news.id, NewsMaterialVersion.capture_kind == capture_kind,
    ).order_by(NewsMaterialVersion.sequence.desc()).limit(1))
    if previous and previous.version_hash == fingerprint:
        previous.last_observed_at = observed_at
        return previous, False
    if previous:
        prior_payload = previous.payload["material"]
        fields = ("title", "summary", "url", "publisher_url", "status", "published_at", "updated_at", "raw_hash", "body_excerpt")
        changes = [field for field in fields if prior_payload.get(field) != payload[field]]
    else:
        changes = ["first_capture"]
    row = NewsMaterialVersion(
        news_id=news.id, capture_kind=capture_kind, sequence=previous.sequence + 1 if previous else 1,
        first_observed_at=observed_at, last_observed_at=observed_at, canonical_url=canonical,
        version_hash=fingerprint, content_hash=body_hash, payload={"material": payload, "changes": changes},
    )
    db.add(row)
    db.flush()
    if capture_kind == "feed" or material.status == "page_observed":
        record_duplicates(db, news, canonical, body_hash, capture_kind)
    return row, True


def record_duplicates(db, news, canonical, content_hash, capture_kind):
    values = set()
    if canonical:
        candidates = select(NewsMaterialVersion.news_id).where(NewsMaterialVersion.canonical_url == canonical)
        values.update((other, "same_original_url", canonical) for other in db.scalars(
            candidates.join(NewsItem).where(NewsItem.source_id != news.source_id, NewsItem.is_demo == news.is_demo)
        ))
        # Historical rows have no capture records. Compare their stored URLs without synthesizing snapshots.
        host = urlsplit(canonical).hostname
        legacy = db.scalars(select(NewsItem).where(
            NewsItem.source_id != news.source_id, NewsItem.is_demo == news.is_demo,
            or_(NewsItem.url.icontains(host, autoescape=True), NewsItem.official_url.icontains(host, autoescape=True)),
        ))
        values.update((other.id, "same_original_url", canonical) for other in legacy
                      if canonical == canonical_url(other.official_url or other.url))
    if content_hash and canonical:
        matches = select(NewsMaterialVersion.news_id).join(NewsItem).where(
            NewsMaterialVersion.news_id != news.id, NewsItem.is_demo == news.is_demo,
            NewsMaterialVersion.capture_kind == capture_kind, NewsMaterialVersion.content_hash == content_hash,
            NewsMaterialVersion.canonical_url != canonical,
        )
        values.update((other, "possible_same_content", content_hash) for other in db.scalars(matches))
    for other, reason, value in sorted(values):
        left, right = sorted((news.id, other))
        db.execute(insert(NewsDuplicate).values(
            left_id=left, right_id=right, reason=reason, matching_value=value,
        ).on_conflict_do_nothing(constraint="uq_news_duplicate_reason"))


def material_history(db, news, can_capture, limit, offset):
    versions = db.scalars(select(NewsMaterialVersion).where(NewsMaterialVersion.news_id == news.id)
                          .order_by(NewsMaterialVersion.first_observed_at.desc(), NewsMaterialVersion.id)
                          .offset(offset).limit(limit))
    duplicates = db.scalars(select(NewsDuplicate).where(or_(
        NewsDuplicate.left_id == news.id, NewsDuplicate.right_id == news.id,
    )).order_by(NewsDuplicate.created_at.desc(), NewsDuplicate.id).limit(100))
    original = material_from_item(news)
    recent = db.scalar(select(NewsMaterialVersion).where(
        NewsMaterialVersion.news_id == news.id, NewsMaterialVersion.capture_kind == "page",
    ).order_by(NewsMaterialVersion.sequence.desc()).limit(1))
    return MaterialHistoryOut(
        identity=source_identity(db, news.source), original=original,
        canonical_url=canonical_url(original.publisher_url or original.url),
        first_fetched_at=news.fetched_at, can_capture=can_capture,
        evidence_checks=evidence_matches(news, Material.model_validate(recent.payload["material"]) if recent else original),
        versions=[MaterialVersionOut.model_validate({
            "capture_kind": row.capture_kind, "sequence": row.sequence, "first_observed_at": row.first_observed_at,
            "last_observed_at": row.last_observed_at, "canonical_url": row.canonical_url, "content_hash": row.content_hash,
            "version_hash": row.version_hash, **row.payload,
        }) for row in versions],
        duplicates=[DuplicateOut(news_id=row.right_id if row.left_id == news.id else row.left_id,
                                  reason=row.reason, matching_value=row.matching_value) for row in duplicates],
    )


def evidence_matches(news, material: Material):
    excerpt = " ".join((material.body_excerpt or "").split())
    if not news.event:
        return []
    return [
        {"id": item.id, "status": "located_in_page_excerpt" if excerpt and item.quote
         and " ".join(item.quote.split()) in excerpt and item.url == news.url else "unverified"}
        for item in news.event.evidence
    ]


def fetch_history(db, source: Source, limit: int, offset: int):
    now = utcnow()
    query = select(SourceFetchAttempt).where(SourceFetchAttempt.source_id == source.id)

    def rate(days):
        count, successes = db.execute(query.with_only_columns(
            func.count(), func.count().filter(SourceFetchAttempt.result.in_(("success", "not_modified"))),
            maintain_column_froms=True,
        ).where(SourceFetchAttempt.started_at >= now - timedelta(days=days), SourceFetchAttempt.result != "cooldown")).one()
        return FetchRate(attempted=count, successful=successes, success_rate=successes / count if count else None)

    return SourceHistoryOut(
        identity=source_identity(db, source), days_7=rate(7), days_30=rate(30),
        attempts=list(db.scalars(query.order_by(SourceFetchAttempt.started_at.desc(), SourceFetchAttempt.id)
                                 .offset(offset).limit(limit))),
    )
