"""Multi-source EventDossier deep causal analysis via configured LLM (e.g., DeepSeek)."""
from __future__ import annotations

import hashlib
import json
from uuid import UUID

from pydantic import HttpUrl, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.adapters.llm import PROMPT_VERSION, ModelAdapter, get_model_adapter
from app.config import Settings
from app.dossier_models import DossierArticle, EventDossier
from app.errors import AppError
from app.evidence import evidence_candidates
from app.models import Event, NewsItem
from app.provenance_models import NewsMaterialVersion
from app.services.analysis import audited_model_call, lock_analysis, persist_event
from app.services.dossier_analysis import source_comparison
from app.services.dossier_audit import visible_members
from app.services.dossiers import CONTENTION_LOCK
from app.services.historical_context import extract_terms
from app.services.news_matching import host
from app.services.official_capture import capture_dossier_official_pages
from app.services.reading import has_material

DEEP_DOSSIER_ANALYSIS_VERSION = f"{PROMPT_VERSION}/dossier-deep-v1"

ROLE_PRIORITY = {
    "official_original": 0,
    "independent_research": 1,
    "independent_media": 2,
    "official_reprint": 3,
    "media_reprint": 4,
    "community_discussion": 5,
    "unverified": 6,
}


def _roundtrip_url(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        return str(HttpUrl(raw))
    except ValidationError:
        return None


def _recall_dossier_prior_events(db: Session, dossier: EventDossier, members_news: list[NewsItem], limit: int = 5) -> list[dict]:
    """Recall up to `limit` strictly prior real events across all dossier member terms (zero future leakage)."""
    texts = [dossier.title, dossier.summary_zh or ""]
    for n in members_news:
        texts.append(n.title or "")
        texts.append(n.summary or "")
    query_terms = extract_terms(*texts)
    if not query_terms:
        return []

    member_ids = {n.id for n in members_news}
    times = [t for n in members_news if (t := (n.published_at or n.fetched_at)) is not None]
    cutoff = min(times) if times else None

    candidates = list(
        db.scalars(
            select(Event)
            .options(joinedload(Event.entities), joinedload(Event.news))
            .where(
                Event.is_demo.is_(False),
                Event.news_item_id.notin_(member_ids),
                (Event.analysis_dossier_id.is_(None) | (Event.analysis_dossier_id != dossier.id)),
            )
            .order_by(Event.created_at.desc())
            .limit(80)
        ).unique()
    )

    scored: list[tuple[float, Event, list[str]]] = []
    for ev in candidates:
        ev_time = (ev.news.published_at if ev.news else None) or ev.created_at
        if cutoff and ev_time and ev_time > cutoff:
            continue
        entity_names = [e.name for e in ev.entities]
        ev_entity_terms = extract_terms(*entity_names)
        ev_text_terms = extract_terms(ev.title, ev.summary)
        entity_hits = query_terms & ev_entity_terms
        text_hits = query_terms & ev_text_terms
        score = len(entity_hits) * 3.0 + len(text_hits - entity_hits) * 1.0
        if score >= 3.0 or (len(entity_hits) >= 1 and len(text_hits) >= 1):
            matched = sorted(entity_hits) + sorted(text_hits - entity_hits)
            scored.append((score, ev, matched[:5]))

    scored.sort(key=lambda item: (item[0], item[1].created_at), reverse=True)
    result = []
    for _, ev, matched in scored[:limit]:
        ev_date = (ev.news.published_at if ev.news and ev.news.published_at else ev.created_at)
        result.append({
            "event_id": str(ev.id),
            "date": ev_date.strftime("%Y-%m-%d") if ev_date else None,
            "title": ev.title,
            "summary": ev.summary[:240],
            "entities": [e.name for e in ev.entities][:6],
            "matched_terms": matched,
        })
    return result


def prepare_deep_dossier(db: Session, dossier_id: UUID, settings: Settings) -> tuple[EventDossier, list[dict], list[dict], str | None, dict | None]:
    dossier = db.get(EventDossier, dossier_id)
    members: list[DossierArticle] = visible_members(db, dossier_id) if dossier else []
    if not dossier or not members:
        raise AppError("DOSSIER_NOT_FOUND", "未找到可用的事件档案。", 404)

    ordered = sorted(
        members,
        key=lambda m: (
            ROLE_PRIORITY.get(m.role, 9),
            m.snapshot.get("published_at") or "9999",
            str(m.news_id),
        ),
    )

    member_news_map: dict[UUID, NewsItem] = {}
    news_ids = [m.news_id for m in ordered]
    for n in db.scalars(
        select(NewsItem).options(joinedload(NewsItem.source)).where(NewsItem.id.in_(news_ids))
    ):
        member_news_map[n.id] = n

    # Preload latest observed page capture and feed version for each member
    latest_pages: dict[UUID, NewsMaterialVersion] = {}
    latest_feeds: dict[UUID, NewsMaterialVersion] = {}
    for mv in db.scalars(
        select(NewsMaterialVersion)
        .where(NewsMaterialVersion.news_id.in_(news_ids))
        .order_by(NewsMaterialVersion.news_id, NewsMaterialVersion.sequence.desc())
    ):
        if mv.capture_kind == "page" and mv.news_id not in latest_pages:
            mat = (mv.payload or {}).get("material") or {}
            if mat.get("status") == "page_observed" and mat.get("body_excerpt"):
                latest_pages[mv.news_id] = mv
        elif mv.capture_kind == "feed" and mv.news_id not in latest_feeds:
            latest_feeds[mv.news_id] = mv

    sources: list[dict] = []
    excluded: list[dict] = []
    used_groups: set[str] = set()
    included_news: list[NewsItem] = []

    for member in ordered:
        news = member_news_map.get(member.news_id)
        info = member.snapshot or {}
        reason = {"news_id": str(member.news_id), "source_name": info.get("source"), "role": member.role}
        if news is None or news.is_demo:
            excluded.append(dict(reason, code="demo_or_missing"))
            continue

        feed_mv = latest_feeds.get(news.id)
        feed_mat = (feed_mv.payload or {}).get("material", {}) if feed_mv else {}
        page_mv = latest_pages.get(news.id)
        page_mat = (page_mv.payload or {}).get("material", {}) if page_mv else {}

        raw_url = _roundtrip_url(feed_mat.get("url") or info.get("url") or news.url)
        if not raw_url:
            excluded.append(dict(reason, code="invalid_url"))
            continue

        title = (feed_mat.get("title") or info.get("title") or news.title or "")[:500]
        summary = (feed_mat.get("summary") or info.get("summary") or news.summary or "")[:1000]
        page_excerpt = (page_mat.get("body_excerpt") or "")[:1000]

        if not has_material(summary, page_excerpt):
            excluded.append(dict(reason, code="insufficient_material"))
            continue

        # Assign distinct independence_group per distinct channel/publisher so multi-source grounding holds honestly
        if member.role in {"official_original", "independent_research", "independent_media"} and member.origin:
            group = member.origin
        else:
            src_host = host(news.source.website_url) if news.source else ""
            group = f"channel:{src_host or news.source_id}"
        if group in used_groups:
            group = f"{group}:{news.source_id}"
        if group in used_groups:
            excluded.append(dict(reason, code="duplicate_origin"))
            continue

        source_kind = news.source.source_kind if news.source else "unverified"
        row: dict = {
            "news_item_id": str(news.id),
            "source_id": str(news.source_id),
            "source_name": news.source.name if news.source else info.get("source") or "unknown",
            "source_kind": source_kind,
            "role": member.role,
            "url": raw_url,
            "published_at": info.get("published_at") or (news.published_at.isoformat() if news.published_at else None),
            "independence_group": group,
            "permission": {},
            "title": title,
            "summary": summary,
        }
        if feed_mv is not None:
            row["material_id"] = str(feed_mv.id)
            row["material_version"] = feed_mv.sequence
            row["material_hash"] = feed_mv.version_hash
        if page_excerpt:
            row["page_excerpt"] = page_excerpt
            row["page_url"] = page_mat.get("url")
            row["page_version"] = page_mv.sequence

        try:
            evidence_candidates(row)
        except AppError:
            excluded.append(dict(reason, code="unverified_material"))
            continue

        if len(sources) >= 8:
            excluded.append(dict(reason, code="input_limit"))
            continue

        sources.append(row)
        used_groups.add(group)
        included_news.append(news)

    key = None
    snapshot = None
    if len(sources) >= 2 and len({s["independence_group"] for s in sources}) >= 2:
        prior = _recall_dossier_prior_events(db, dossier, included_news)
        comparison = source_comparison(sources)
        snapshot = {
            "evidence_sources": sources,
            "source_kind": "multiple",
            "source_name": f"多来源事件卷宗：{dossier.title[:80]}",
            "domain": dossier.category,
            "dossier_id": str(dossier.id),
            "analysis_version": DEEP_DOSSIER_ANALYSIS_VERSION,
            "comparison": comparison,
        }
        if prior:
            snapshot["prior_events_context"] = prior
        from app.services.prediction_tracker import collect_evolution_lessons

        lessons = collect_evolution_lessons(db, domain=dossier.category, limit=5)["prompt_rules"]
        if lessons:
            snapshot["calibration_lessons"] = lessons
        key_material = {
            "dossier_id": str(dossier.id),
            "sources": [
                {
                    "news_item_id": s["news_item_id"],
                    "url": s["url"],
                    "summary": s["summary"],
                    "page_excerpt": s.get("page_excerpt", ""),
                }
                for s in sources
            ],
            "provider": settings.llm_provider,
            "model": settings.llm_model,
            "version": DEEP_DOSSIER_ANALYSIS_VERSION,
        }
        key = hashlib.sha256(json.dumps(key_material, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    return dossier, sources, excluded, key, snapshot


def run_deep_dossier_analysis(
    db: Session,
    dossier_id: UUID,
    settings: Settings,
    *,
    request_id: str | None = None,
    capture_official: bool = False,
    adapter: ModelAdapter | None = None,
) -> dict:
    """Run deep 5-step causal analysis across a multi-source EventDossier using the configured LLM."""
    capture_summary = None
    if capture_official:
        capture_summary = capture_dossier_official_pages(db, dossier_id, settings)

    dossier, sources, excluded, key, snapshot = prepare_deep_dossier(db, dossier_id, settings)
    if not key or snapshot is None:
        raise AppError(
            "DOSSIER_INSUFFICIENT_MATERIAL",
            "多源深度分析至少需要 2 条来自不同渠道且含实质内容的真实资讯。",
            422,
        )

    anchor_news = db.get(NewsItem, dossier.anchor_news_id)
    if anchor_news is None:
        anchor_news = db.get(NewsItem, UUID(sources[0]["news_item_id"]))
    if anchor_news is None:
        raise AppError("DOSSIER_NOT_FOUND", "未找到卷宗锚点资讯。", 404)

    lock_analysis(db, anchor_news.id)
    existing = db.scalar(
        select(Event).where(Event.analysis_dossier_id == dossier.id, Event.analysis_key == key)
    )
    if existing is not None:
        return {
            "dossier_id": str(dossier.id),
            "event_id": str(existing.id),
            "reused": True,
            "source_count": len(sources),
            "captured_pages": sum(1 for s in sources if s.get("page_excerpt")),
            "prior_events_count": len(snapshot.get("prior_events_context") or []),
            "capture_summary": capture_summary,
            "excluded": excluded,
        }

    if adapter is None:
        if not settings.llm_configured:
            raise AppError("LLM_NOT_CONFIGURED", "未配置已授权的模型 API，无法执行多源卷宗深度分析。", 503)
        adapter = get_model_adapter(settings)

    purpose = f"dossier_deep:{dossier.id}:{key[:16]}"
    with audited_model_call(db, anchor_news, adapter, settings, request_id=request_id, purpose=purpose):
        output = adapter.analyze(snapshot)
        adapter.telemetry.stage = "grounding_and_persistence"
        db.execute(CONTENTION_LOCK)
        event = persist_event(
            db,
            anchor_news,
            output,
            provider=settings.llm_provider,
            model_name=settings.llm_model,
            snapshot=snapshot,
            dossier_id=dossier.id,
            analysis_key=key,
        )

    return {
        "dossier_id": str(dossier.id),
        "event_id": str(event.id),
        "reused": False,
        "source_count": len(sources),
        "captured_pages": sum(1 for s in sources if s.get("page_excerpt")),
        "prior_events_count": len(snapshot.get("prior_events_context") or []),
        "capture_summary": capture_summary,
        "excluded": excluded,
    }
