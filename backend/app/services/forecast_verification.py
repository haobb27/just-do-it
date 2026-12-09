"""Forecast outcome verification assistant and post-resolution error retrospective log."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.forecast_schemas import ForecastDefinition, ForecastReviewOut, Label, Note
from app.models import (
    Event,
    Forecast,
    ForecastOutcome,
    ForecastRetrospective,
    ForecastReview,
    NewsItem,
    utcnow,
)
from app.provenance_models import NewsMaterialVersion
from app.services.forecasts import read_forecast
from app.services.historical_context import extract_terms

ErrorCategory = Literal[
    "accurate",
    "timing_mismatch",
    "direction_error",
    "assumption_invalidated",
    "external_shock",
    "data_unavailable",
    "overconfident",
]


class RetrospectiveCreate(BaseModel):
    reviewer: Label
    error_category: ErrorCategory
    root_cause: Note
    lesson_learned: Note


def _same_https_host(url: str | None, website_url: str) -> bool:
    if not url:
        return False
    try:
        parts = urlsplit(url)
        target_host = urlsplit(website_url).hostname
        return (
            parts.scheme == "https"
            and parts.hostname == target_host
            and parts.username is None
            and parts.password is None
            and parts.port in (None, 443)
        )
    except ValueError:
        return False


def check_forecast_outcome(db: Session, forecast_id: UUID) -> dict:
    """Gather official publications inside [horizon_start, deadline] and prepare a 1-click review suggestion."""
    forecast = db.get(Forecast, forecast_id)
    if forecast is None or forecast.definition is None:
        raise AppError("FORECAST_NOT_FOUND", "未找到该预测记录。", 404)
    if forecast.status in {"draft", "pending_review"}:
        raise AppError("FORECAST_NOT_PUBLISHED", "尚未发布的预测草案无法执行到期核验。", 409)

    definition = ForecastDefinition.model_validate(forecast.definition)
    if definition.scenario is not None:
        raise AppError("FORECAST_CONDITIONAL_REVIEW", "情景假设预测暂不支持现实资料核验。", 409)

    now = utcnow()
    is_due = now >= definition.deadline
    website_str = str(definition.source_website)

    # Query official articles from this forecast's registered verification source inside [horizon_start, deadline]
    candidates = list(
        db.scalars(
            select(NewsItem)
            .where(
                NewsItem.source_id == definition.source_id,
                NewsItem.is_demo == definition.is_demo,
                func.coalesce(NewsItem.published_at, NewsItem.fetched_at) >= definition.horizon_start,
                func.coalesce(NewsItem.published_at, NewsItem.fetched_at) <= definition.deadline,
            )
            .order_by(func.coalesce(NewsItem.published_at, NewsItem.fetched_at).asc(), NewsItem.id)
            .limit(80)
        ).all()
    )

    # Preload any captured official page excerpts for these items
    page_excerpts: dict[UUID, str] = {}
    if candidates:
        cand_ids = [c.id for c in candidates]
        for mv in db.scalars(
            select(NewsMaterialVersion)
            .where(NewsMaterialVersion.news_id.in_(cand_ids), NewsMaterialVersion.capture_kind == "page")
            .order_by(NewsMaterialVersion.news_id, NewsMaterialVersion.sequence.desc())
        ):
            if mv.news_id not in page_excerpts:
                mat = (mv.payload or {}).get("material") or {}
                if mat.get("status") == "page_observed" and mat.get("body_excerpt"):
                    page_excerpts[mv.news_id] = mat["body_excerpt"]

    metric_terms = extract_terms(definition.rule.metric, definition.question)
    matched_items = []
    for item in candidates:
        excerpt = page_excerpts.get(item.id, "")
        item_terms = extract_terms(item.title, item.summary, excerpt)
        overlap = sorted(metric_terms & item_terms)
        report_url = item.official_url if _same_https_host(item.official_url, website_str) else (
            item.url if _same_https_host(item.url, website_str) else None
        )
        if not report_url:
            continue
        ts = item.published_at or item.fetched_at
        if ts > now:
            continue
        score = len(overlap)
        matched_items.append({
            "news_id": str(item.id),
            "title": item.title,
            "url": report_url,
            "published_at": ts.isoformat(),
            "matched_terms": overlap[:8],
            "relevance_score": score,
            "excerpt": (excerpt or item.summary or item.title)[:450],
        })

    # Prioritize term-matched official announcements; keep strong matches (>=1 metric term) for count suggestions
    matched_items.sort(key=lambda row: (row["relevance_score"], row["published_at"]), reverse=True)
    strong_matches = [m for m in matched_items if m["relevance_score"] >= 1]
    effective_matches = strong_matches if strong_matches else matched_items[:5]

    observed_count = Decimal(len(strong_matches))
    threshold = definition.rule.threshold
    if is_due:
        if observed_count >= threshold and strong_matches:
            suggested_outcome = "occurred"
            suggested_rationale = (
                f"在观察窗口 [{definition.horizon_start:%Y-%m-%d} ~ {definition.deadline:%Y-%m-%d}] 内，"
                f"官方来源 {definition.source_name} 匹配到 {len(strong_matches)} 篇相关公告，"
                f"达到阈值 {threshold} {definition.rule.unit}（请人工核对原文摘录后确认结算）。"
            )
        elif len(candidates) > 0:
            suggested_outcome = "not_occurred"
            suggested_rationale = (
                f"观察窗口内官方来源 {definition.source_name} 共观测到 {len(candidates)} 条动态，"
                f"其中匹配指标「{definition.rule.metric}」的公告为 {len(strong_matches)} 篇，"
                f"未达到阈值 {threshold} {definition.rule.unit}（请人工复核确认）。"
            )
        else:
            suggested_outcome = "uncertain"
            suggested_rationale = (
                f"观察窗口内暂未抓取到来自 {definition.source_name} 的官方记录，请先同步最新数据源或人工核查官网后结算。"
            )
    else:
        suggested_outcome = "pending_deadline"
        suggested_rationale = (
            f"预测将于 {definition.deadline:%Y-%m-%d %H:%M UTC} 截止，当前已提前监测到 "
            f"{len(strong_matches)} 篇匹配官方动态（未到期前不可正式结算）。"
        )

    previous_reviews = list(
        db.scalars(
            select(ForecastReview)
            .where(ForecastReview.forecast_id == forecast.id)
            .order_by(ForecastReview.sequence.asc())
        ).all()
    )
    expected_review = previous_reviews[-1].sequence if previous_reviews else 0

    # Build ready-to-submit OfficialReport candidate list (bounded <= 12, valid period_start/period_end)
    report_available_at = min(now, definition.deadline) if not is_due else now
    suggested_reports = []
    if is_due and effective_matches:
        for row in effective_matches[:12]:
            suggested_reports.append({
                "report_url": row["url"],
                "excerpt": row["excerpt"][:950],
                "period_start": definition.horizon_start.isoformat(),
                "period_end": definition.deadline.isoformat(),
                "available_at": report_available_at.isoformat(),
                "value": str(observed_count),
            })

    return {
        "forecast_id": str(forecast.id),
        "event_id": str(forecast.event_id),
        "status": forecast.status,
        "is_due": is_due,
        "horizon_start": definition.horizon_start.isoformat(),
        "deadline": definition.deadline.isoformat(),
        "source_name": definition.source_name,
        "source_website": website_str,
        "rule": definition.rule.model_dump(mode="json"),
        "window_total_items": len(candidates),
        "matched_count": len(strong_matches),
        "matched_official_items": effective_matches[:12],
        "suggested_outcome": suggested_outcome,
        "suggested_value": str(observed_count),
        "suggested_rationale": suggested_rationale,
        "suggested_review_payload": {
            "expected_review": expected_review,
            "reviewer": "",
            "rationale": suggested_rationale,
            "reports": suggested_reports,
            "replace_previous": False,
            "unavailable": is_due and len(suggested_reports) == 0,
        },
    }


def _retrospective_out(row: ForecastRetrospective, forecast: Forecast | None = None, event: Event | None = None) -> dict:
    return {
        "id": str(row.id),
        "forecast_id": str(row.forecast_id),
        "event_id": str(forecast.event_id) if forecast else None,
        "event_title": event.title if event else None,
        "proposition": forecast.proposition if forecast else None,
        "outcome": row.outcome,
        "brier_score": float(row.brier_score) if row.brier_score is not None else None,
        "error_category": row.error_category,
        "reviewer": row.reviewer,
        "root_cause": row.root_cause,
        "lesson_learned": row.lesson_learned,
        "evidence_snapshot": row.evidence_snapshot or {},
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def create_retrospective(db: Session, forecast_id: UUID, body: RetrospectiveCreate) -> dict:
    """Append a post-resolution error attribution & calibration retrospective record for a resolved forecast."""
    forecast = db.get(Forecast, forecast_id)
    if forecast is None or forecast.definition is None:
        raise AppError("FORECAST_NOT_FOUND", "未找到该预测记录。", 404)
    if forecast.status not in {"resolved", "undeterminable"}:
        raise AppError("FORECAST_NOT_RESOLVED", "仅已结算或判定无法判定的预测可记录误差复盘日志。", 409)

    now = utcnow()
    detail = read_forecast(db, forecast, now)
    outcome_row = db.scalar(select(ForecastOutcome).where(ForecastOutcome.forecast_id == forecast.id))
    outcome = outcome_row.outcome if outcome_row else (detail.reviews[-1].outcome if detail.reviews else forecast.status)

    # Extract latest pre-window Brier score if available
    brier = None
    for ver in reversed(detail.versions):
        if ver.brier_score is not None:
            brier = ver.brier_score
            break

    reviews_snap = [
        ForecastReviewOut.model_validate(r.model_dump()).model_dump(mode="json")
        for r in detail.reviews[-2:]
    ]
    entry = ForecastRetrospective(
        forecast_id=forecast.id,
        outcome=outcome,
        brier_score=brier,
        error_category=body.error_category,
        reviewer=body.reviewer.strip(),
        root_cause=body.root_cause.strip(),
        lesson_learned=body.lesson_learned.strip(),
        evidence_snapshot={
            "probability": str(forecast.probability) if forecast.probability is not None else None,
            "review_count": len(detail.reviews),
            "latest_reviews": reviews_snap,
        },
        created_at=now,
    )
    db.add(entry)
    db.flush()
    event = db.get(Event, forecast.event_id)
    return _retrospective_out(entry, forecast, event)


def list_retrospectives(
    db: Session,
    *,
    forecast_id: UUID | None = None,
    error_category: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """List append-only forecast error retrospectives with category breakdown and average Brier score."""
    query = select(ForecastRetrospective).order_by(ForecastRetrospective.created_at.desc(), ForecastRetrospective.id)
    if forecast_id is not None:
        query = query.where(ForecastRetrospective.forecast_id == forecast_id)
    if error_category:
        query = query.where(ForecastRetrospective.error_category == error_category)
    all_rows = list(db.scalars(query).all())

    forecast_ids = {r.forecast_id for r in all_rows}
    forecasts_map = {
        f.id: f for f in db.scalars(select(Forecast).where(Forecast.id.in_(forecast_ids)))
    } if forecast_ids else {}
    event_ids = {f.event_id for f in forecasts_map.values()}
    events_map = {
        e.id: e for e in db.scalars(select(Event).where(Event.id.in_(event_ids)))
    } if event_ids else {}

    category_counts = Counter(r.error_category for r in all_rows)
    briers = [float(r.brier_score) for r in all_rows if r.brier_score is not None]
    avg_brier = round(sum(briers) / len(briers), 4) if briers else None

    page_rows = all_rows[offset : offset + limit]
    return {
        "total": len(all_rows),
        "limit": limit,
        "offset": offset,
        "summary": {
            "avg_brier_score": avg_brier,
            "scored_count": len(briers),
            "by_error_category": dict(category_counts),
        },
        "items": [
            _retrospective_out(r, forecasts_map.get(r.forecast_id), events_map.get(forecasts_map[r.forecast_id].event_id) if r.forecast_id in forecasts_map else None)
            for r in page_rows
        ],
    }
