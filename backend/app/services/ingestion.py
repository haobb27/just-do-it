import logging
from datetime import timedelta
from time import monotonic

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.adapters.sources import (
    HUGGING_FACE_BLOG_URL,
    FeedNotModified,
    FeedRateLimited,
    get_source_adapter,
    parse_retry_after,
)
from app.config import Settings
from app.errors import AppError
from app.global_sources import ARXIV_AI, BY_NAME, catalog_source
from app.models import NewsItem, Source, utcnow
from app.provenance_models import SourceFetchAttempt
from app.schemas import IngestionResult, SourceOut
from app.seed import SOURCE_DOMAIN_MAP
from app.services.provenance import material_from_item, observe_material, record_source_identity

CACHE_INTERVALS = {"gdelt_doc": timedelta(minutes=10), "github_releases": timedelta(minutes=5), "aihot": timedelta(minutes=5)}
UNSPECIFIED_BACKOFF = timedelta(minutes=30)
HF_FAILURE_COOLDOWN = timedelta(minutes=15)
MAX_GDELT_RATE_LIMIT_STREAK = 4
logger = logging.getLogger("futurelens.ingestion")


def source_health(source: Source, has_cached_news: bool) -> SourceOut:
    error_code = source.last_error.partition(":")[0] if source.last_status == "error" and source.last_error else None
    health = {
        "FEED_RATE_LIMITED": "rate_limited",
        "FEED_TIMEOUT": "network_error",
        "FEED_NETWORK_ERROR": "network_error",
        "FEED_HTTP_ERROR": "upstream_error",
    }.get(error_code, "unavailable" if source.last_status == "error" else "success" if source.last_status == "ok" else "pending")
    policy_obj = catalog_source(source)
    policy_dict = None
    if policy_obj is not None:
        from app.config import get_settings

        policy_dict = {**policy_obj.policy(), "model_analysis": get_settings().catalog_analysis_enabled}
    return SourceOut.model_validate(source).model_copy(update={
        "health": health, "last_error_code": error_code, "has_cached_news": has_cached_news,
        "policy": policy_dict,
    })


def ingest_source(db: Session, source: Source, settings: Settings) -> IngestionResult:
    start, timer = utcnow(), monotonic()
    # A source's validators, cooldown and observations must advance in request order.
    source = db.scalars(select(Source).where(Source.id == source.id).with_for_update()
                        .execution_options(populate_existing=True)).one()
    policy = catalog_source(source)
    interval = timedelta(seconds=3) if policy and policy.endpoint == ARXIV_AI else CACHE_INTERVALS.get(source.adapter_type)
    failure_interval = HF_FAILURE_COOLDOWN if source.feed_url == HUGGING_FACE_BLOG_URL else interval
    adapter = None

    def finish(result, inserted=0, updated=0, duplicates=0, exc=None):
        headers = getattr(adapter, "response_headers", {})
        returned = getattr(adapter, "returned", None)
        pages = getattr(adapter, "pages", 0)
        db.add(SourceFetchAttempt(
            source_id=source.id, started_at=start, finished_at=utcnow(), duration_ms=int((monotonic() - timer) * 1000),
            http_status=getattr(adapter, "http_status", None), result=result, inserted=inserted, updated=updated,
            duplicates=duplicates, returned=returned, pages=pages, error_code=exc.code if exc else None, failure_reason=exc.message if exc else None,
            retry_after=headers.get("retry-after"), etag=headers.get("etag"), last_modified=headers.get("last-modified"),
        ))
        response = IngestionResult(
            source_id=source.id, source_name=source.name,
            status={"failed": "error", "cooldown": "cached"}.get(result, "ok"),
            inserted=inserted, updated=updated, skipped=updated + duplicates, returned=returned,
            duplicates=duplicates, pages=pages,
            error=source.last_error if result in {"failed", "cooldown"} else None, next_fetch_at=source.next_fetch_at,
        )
        db.commit()
        return response

    if source.next_fetch_at and source.next_fetch_at > utcnow():
        return finish("cooldown")
    source.last_fetched_at = utcnow()
    logger.info("Feed attempt source_id=%s adapter=%s", source.id, source.adapter_type)
    outcome = "success"
    try:
        if not policy and (source.name in BY_NAME or source.adapter_type in {"govuk_global", "global_rss"}):
            raise AppError("FEED_POLICY_MISMATCH", "来源配置与登记许可入口不一致。", 409)
        adapter = get_source_adapter(source.adapter_type, settings)
        prior = db.scalar(select(SourceFetchAttempt).where(
            SourceFetchAttempt.source_id == source.id, SourceFetchAttempt.result == "success",
        ).order_by(SourceFetchAttempt.started_at.desc(), SourceFetchAttempt.id.desc()).limit(1))
        if prior and hasattr(adapter, "validators"):
            adapter.validators = {
                key: value for key, value in (("If-None-Match", prior.etag), ("If-Modified-Since", prior.last_modified))
                if value
            }
        try:
            articles = adapter.fetch(source.feed_url)
        except FeedNotModified:
            if not prior or not getattr(adapter, "validators", {}):
                raise AppError("FEED_UNEXPECTED_304", "资讯源在没有已知版本校验器时返回 HTTP 304。", 502) from None
            outcome, articles = "not_modified", []
    except AppError as exc:
        headers = getattr(adapter, "response_headers", {})
        status = getattr(adapter, "http_status", None)
        retry = parse_retry_after(headers.get("retry-after"), utcnow())
        if policy:
            source.rate_limit_streak = min(source.rate_limit_streak + 1, 6)
            cooldown = timedelta(minutes=2 ** (source.rate_limit_streak - 1))
            if status in (403, 429):
                cooldown = max(cooldown, timedelta(minutes=30))
            source.next_fetch_at = max(utcnow() + cooldown, retry) if retry else utcnow() + cooldown
        elif failure_interval is not None or isinstance(exc, FeedRateLimited) or status and status >= 500 or retry:
            now = utcnow()
            source.next_fetch_at = now + (failure_interval or timedelta(minutes=5))
            if isinstance(exc, FeedRateLimited):
                backoff = UNSPECIFIED_BACKOFF
                if source.adapter_type == "gdelt_doc":
                    source.rate_limit_streak = min(source.rate_limit_streak + 1, MAX_GDELT_RATE_LIMIT_STREAK)
                    backoff *= 2 ** (source.rate_limit_streak - 1)
                retry = exc.retry_at if exc.retry_at and exc.retry_at > now else now + backoff
            if retry:
                source.next_fetch_at = max(source.next_fetch_at, retry)
        source.last_status = "error"
        source.last_error = f"{exc.code}: {exc.message}"
        logger.warning("Feed failed source_id=%s code=%s retry_at=%s", source.id, exc.code, source.next_fetch_at)
        return finish("failed", exc=exc)
    inserted = updated = duplicates = 0
    observed = utcnow()
    if articles:
        db.execute(text("SELECT pg_advisory_xact_lock(710025)"))
    for article in articles:
        statement = (
            insert(NewsItem)
            .values(
                source_id=source.id,
                external_id=article.external_id,
                title=article.title,
                summary=article.summary,
                url=article.url,
                published_at=article.published_at,
                official_url=article.official_url if source.source_kind == "official" else None,
                source_updated_at=article.source_updated_at,
                source_category=article.source_category,
                domain=policy.domain if policy else SOURCE_DOMAIN_MAP.get(source.name, "ai"),
                is_demo=False,
            )
            .on_conflict_do_nothing(constraint="uq_news_source_external")
            .returning(NewsItem.id)
        )
        if db.scalar(statement) is not None:
            inserted += 1
            new = True
        else:
            new = False
        news = db.scalars(select(NewsItem).where(
            NewsItem.source_id == source.id, NewsItem.external_id == article.external_id,
        )).one()
        if news.is_demo:
            duplicates += 1
            continue
        version, changed = observe_material(db, news, "feed", material_from_item(news, article), observed,
                                            compare_body=article.source_category != "software_release" or bool(article.original_summary))
        if not new:
            if changed and (version.sequence > 1 or any(getattr(news, key) != getattr(article, key)
                               for key in ("title", "summary", "url", "published_at", "source_updated_at"))):
                updated += 1
            else:
                duplicates += 1
    if getattr(adapter, "http_status", None) in (200, 304):
        record_source_identity(db, source, observed)
    source.last_success_at = utcnow()
    source.next_fetch_at = source.last_success_at + interval if interval is not None else None
    source.last_status = "ok"
    source.last_error = None
    source.rate_limit_streak = 0
    logger.info("Feed succeeded source_id=%s inserted=%s", source.id, inserted)
    return finish(outcome, inserted, updated, duplicates)


def select_sources(db: Session, ids):
    query = select(Source).where(Source.enabled.is_(True), Source.adapter_type != "demo")
    if ids is None:
        query = query.where(Source.adapter_type != "gdelt_doc")
    else:
        query = query.where(Source.id.in_(ids))
    sources = list(db.scalars(query.order_by(Source.name)))
    if ids is not None and {source.id for source in sources} != set(ids):
        raise AppError("SOURCE_NOT_FOUND", "请求中存在不存在、禁用或演示数据源。", 404)
    if not sources:
        raise AppError("NO_SOURCES", "没有启用的资讯源，请先运行数据源初始化。", 409)
    return sources
