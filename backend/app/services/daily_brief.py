"""Morning Decision Cockpit & 1-Click Warmup Service."""
from __future__ import annotations

from datetime import timedelta, timezone
import threading
import time
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.config import Settings
from app.models import Event, ImpactRelation, NewsItem, utcnow
from app.services.curated_feed import get_curated_feed
from app.services.llm_byok import auto_analyze_high_signal_news
from app.services.llm_translate import translate_news_batch
from app.services.local_worker_llm import get_local_worker_status, resolve_worker_llm_settings
from app.services.market_anchor import map_text_to_tickers
from app.services.paper_portfolio import list_paper_positions
from app.services.prediction_tracker import (
    collect_evolution_lessons,
    list_prediction_checks,
    run_due_prediction_checks,
)
from app.services.probability_calibration import build_calibration_profile
from app.services.quant_engine import build_quant_radar
from app.services.translations import news_translations

_BJ_TZ = timezone(timedelta(hours=8))
_BRIEF_CACHE_LOCK = threading.Lock()
_BRIEF_CACHE: tuple[float, dict[str, Any]] | None = None
_BRIEF_CACHE_TTL_SECONDS = 45.0


def invalidate_daily_brief_cache() -> None:
    global _BRIEF_CACHE
    with _BRIEF_CACHE_LOCK:
        _BRIEF_CACHE = None


def build_daily_brief(
    db: Session,
    settings: Settings | None = None,
    *,
    client: httpx.Client | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Assemble the unified 1-minute Morning Decision Cockpit payload."""
    global _BRIEF_CACHE
    if use_cache and client is None:
        now_mono = time.monotonic()
        with _BRIEF_CACHE_LOCK:
            if _BRIEF_CACHE is not None and now_mono - _BRIEF_CACHE[0] < _BRIEF_CACHE_TTL_SECONDS:
                return _BRIEF_CACHE[1]
    now = utcnow()
    bj_date = now.astimezone(_BJ_TZ).date().isoformat()

    # 1. Today's curated feed stats
    curated = get_curated_feed(db, target_date=bj_date, domain="all", limit=30)
    curated_rows = curated.get("rows") or []
    untranslated_count = 0
    analyzed_today_count = 0
    for row in curated_rows:
        news_obj = row[1]
        tr = row[2]
        if news_obj.event is not None:
            analyzed_today_count += 1
        title = str(news_obj.title or "")
        has_zh_chars = any("\u4e00" <= ch <= "\u9fff" for ch in title)
        if not has_zh_chars and not (tr and tr.title_zh):
            untranslated_count += 1

    # 2. Top 3 recently analyzed global events
    recent_events = list(
        db.scalars(
            select(Event)
            .options(joinedload(Event.news).joinedload(NewsItem.source))
            .where(Event.is_demo.is_(False))
            .order_by(Event.created_at.desc())
            .limit(3)
        ).unique().all()
    )
    ev_ids = [ev.id for ev in recent_events]
    impact_counts: dict = {}
    if ev_ids:
        for eid, cnt in db.execute(
            select(ImpactRelation.event_id, func.count(ImpactRelation.id))
            .where(ImpactRelation.event_id.in_(ev_ids))
            .group_by(ImpactRelation.event_id)
        ):
            impact_counts[eid] = int(cnt)
    ev_translations = news_translations(db, [ev.news for ev in recent_events if ev.news])

    top_events = []
    for ev in recent_events:
        tr = ev_translations.get(ev.news_item_id)
        title_display = (tr.title_zh if tr and tr.title_zh else ev.title)[:90]
        tickers = map_text_to_tickers(ev.title, ev.summary, domain=ev.domain, limit=2)
        top_events.append(
            {
                "event_id": str(ev.id),
                "news_id": str(ev.news_item_id),
                "title": title_display,
                "domain": ev.domain or "ai",
                "source_name": ev.news.source.name if ev.news and ev.news.source else "来源",
                "impact_count": impact_counts.get(ev.id, 0),
                "tickers": [t["ticker"] for t in tickers],
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            }
        )

    # 3. Top directional quant asset signals (from cached 15-min Yahoo history)
    radar = build_quant_radar(db, settings, days=30, domain="all", market="all", client=client)
    directional_assets = [a for a in radar["assets"] if a["signal_count"] > 0][:4]

    # 4. Paper portfolio + accuracy + calibration + evolution lessons
    paper = list_paper_positions(db, settings, status="all", quote_client=client)
    checks = list_prediction_checks(db, status="all", limit=10)
    cal = build_calibration_profile(db, settings, include_market=True, client=client, use_cache=True)
    lessons = collect_evolution_lessons(db, limit=4)
    worker = get_local_worker_status()

    result = {
        "as_of": now.isoformat(),
        "date": bj_date,
        "feed": {
            "curated_total": len(curated_rows),
            "untranslated_count": untranslated_count,
            "analyzed_today_count": analyzed_today_count,
            "channel_counts": curated.get("channel_counts") or {},
        },
        "top_events": top_events,
        "top_signals": [
            {
                "ticker": a["ticker"],
                "name_zh": a["name_zh"],
                "sector": a["sector"],
                "price": a["price"],
                "currency": a["currency"],
                "change_1d_pct": a["change_1d_pct"],
                "net_score": a["net_score"],
                "stance": a["stance"],
                "signal_count": a["signal_count"],
            }
            for a in directional_assets
        ],
        "portfolio": paper["summary"],
        "accuracy": {
            **checks["summary"],
            "calibration_multiplier": cal["overall"]["multiplier"],
            "calibration_samples": cal["overall"]["sample_count"],
            "calibration_status": cal["overall"]["status"],
            "lessons_count": lessons["total"],
        },
        "worker": worker,
    }
    if use_cache and client is None:
        with _BRIEF_CACHE_LOCK:
            _BRIEF_CACHE = (time.monotonic(), result)
    return result


def run_morning_warmup(
    db: Session,
    settings: Settings,
    *,
    translate_limit: int = 10,
    analyze_limit: int = 1,
    request_id: str | None = None,
) -> dict[str, Any]:
    """One-click morning warmup using BYOK or local worker key: translate curated English + analyze top story + run due checks."""
    effective = settings
    if not effective.llm_configured:
        effective, _ = resolve_worker_llm_settings(settings)

    translated = 0
    analyzed = 0
    checks_verified = 0
    warnings: list[str] = []

    if effective.llm_configured and translate_limit > 0:
        try:
            bj_date = utcnow().astimezone(_BJ_TZ).date().isoformat()
            curated = get_curated_feed(db, target_date=bj_date, domain="all", limit=30)
            curated_ids = [row[1].id for row in (curated.get("rows") or [])]
            tr = translate_news_batch(
                db,
                effective,
                limit=max(translate_limit, len(curated_ids)),
                exclude_aggregators=True,
                news_ids=curated_ids or None,
            )
            translated = int(tr.get("translated", 0))
        except Exception as exc:
            msg = getattr(exc, "message", None) or str(exc) or type(exc).__name__
            warnings.append(f"翻译步骤未完成：{msg[:120]}")

    if effective.llm_configured and analyze_limit > 0:
        try:
            an = auto_analyze_high_signal_news(
                db,
                effective,
                max_items=analyze_limit,
                domain="all",
                min_summary_chars=40,
                dry_run=False,
                request_id=request_id,
            )
            analyzed = int(an.get("analyzed_count", 0))
        except Exception as exc:
            msg = getattr(exc, "message", None) or str(exc) or type(exc).__name__
            warnings.append(f"自动推演未完成：{msg[:120]}")

    try:
        chk = run_due_prediction_checks(db, effective, limit=4)
        checks_verified = int(chk.get("checked", 0))
    except Exception as exc:
        msg = getattr(exc, "message", None) or str(exc) or type(exc).__name__
        warnings.append(f"到期预测核验跳过：{msg[:120]}")

    invalidate_daily_brief_cache()
    return {
        "llm_configured": effective.llm_configured,
        "translated": translated,
        "analyzed": analyzed,
        "checks_verified": checks_verified,
        "warnings": warnings,
    }
