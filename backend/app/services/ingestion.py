from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.adapters.sources import get_source_adapter
from app.config import Settings
from app.errors import AppError
from app.models import NewsItem, Source, utcnow
from app.schemas import IngestionResult


def ingest_source(db: Session, source: Source, settings: Settings) -> IngestionResult:
    source.last_fetched_at = utcnow()
    try:
        articles = get_source_adapter(source.adapter_type, settings).fetch(source.feed_url)
    except AppError as exc:
        source.last_status = "error"
        source.last_error = f"{exc.code}: {exc.message}"
        db.commit()
        return IngestionResult(
            source_id=source.id,
            source_name=source.name,
            status="error",
            inserted=0,
            skipped=0,
            error=source.last_error,
        )
    inserted = 0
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
                domain="ai",
                is_demo=False,
            )
            .on_conflict_do_nothing(constraint="uq_news_source_external")
            .returning(NewsItem.id)
        )
        if db.scalar(statement) is not None:
            inserted += 1
    source.last_status = "ok"
    source.last_error = None
    db.commit()
    return IngestionResult(
        source_id=source.id,
        source_name=source.name,
        status="ok",
        inserted=inserted,
        skipped=len(articles) - inserted,
    )


def select_sources(db: Session, ids):
    query = select(Source).where(Source.enabled.is_(True), Source.adapter_type != "demo")
    if ids is not None:
        query = query.where(Source.id.in_(ids))
    sources = list(db.scalars(query.order_by(Source.name)))
    if ids is not None and {source.id for source in sources} != set(ids):
        raise AppError("SOURCE_NOT_FOUND", "请求中存在不存在、禁用或演示数据源。", 404)
    if not sources:
        raise AppError("NO_SOURCES", "没有启用的资讯源，请先运行数据源初始化。", 409)
    return sources
