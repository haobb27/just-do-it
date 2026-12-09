"""Multi-news 3D convergence synthesis: fuse 2-5 selected news items into one joint causal Event."""
from __future__ import annotations

import hashlib
import json
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.adapters.llm import PROMPT_VERSION, ModelAdapter, get_model_adapter
from app.config import Settings
from app.dossier_models import DossierArticle
from app.errors import AppError
from app.evidence import evidence_candidates
from app.models import Event, NewsItem, utcnow
from app.services.analysis import audited_model_call, lock_analysis, persist_event
from app.services.dossier_analysis import source_comparison
from app.services.dossier_deep_analysis import _recall_dossier_prior_events
from app.services.dossiers import CONTENTION_LOCK, article_row, make_dossier
from app.services.news_matching import load_articles
from app.services.provenance import material_from_item, observe_material
from app.services.reading import has_material
from app.services.translations import news_translations

SYNTHESIS_VERSION = f"{PROMPT_VERSION}/multi-news-synth-v1"


class MultiNewsSynthesizeRequest(BaseModel):
    news_ids: list[UUID] = Field(min_length=2, max_length=5)
    custom_title: str | None = Field(default=None, max_length=120)
    focus_question: str | None = Field(default=None, max_length=280)


def _safe_url(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        return str(HttpUrl(raw))
    except ValidationError:
        return None


def _short_label(text: str, max_len: int = 16) -> str:
    clean = " ".join((text or "").split())
    return clean if len(clean) <= max_len else clean[: max_len - 1] + "…"


def synthesize_multi_news(
    db: Session,
    body: MultiNewsSynthesizeRequest,
    settings: Settings,
    *,
    adapter: ModelAdapter | None = None,
    request_id: str | None = None,
) -> dict:
    """Combine 2-5 real news items into a joint EventDossier and run cross-event causal synthesis."""
    # Preserve order while deduplicating UUIDs
    ordered_ids: list[UUID] = []
    for nid in body.news_ids:
        if nid not in ordered_ids:
            ordered_ids.append(nid)
    if len(ordered_ids) < 2:
        raise AppError("SYNTHESIS_MIN_ITEMS", "合流推演至少需要选择 2 条不同的新闻。", 422)

    rows = list(
        db.scalars(
            select(NewsItem)
            .options(joinedload(NewsItem.source))
            .where(NewsItem.id.in_(ordered_ids))
        ).unique().all()
    )
    by_id = {n.id: n for n in rows}
    selected: list[NewsItem] = []
    for nid in ordered_ids:
        item = by_id.get(nid)
        if item is None:
            raise AppError("NEWS_NOT_FOUND", "所选新闻中有条目不存在，请刷新后重试。", 404)
        if item.is_demo:
            raise AppError("DEMO_NOT_SUPPORTED", "演示数据不参与合流推演。", 422)
        selected.append(item)

    # Ensure feed material versions exist for auditability
    now = utcnow()
    feed_versions = {}
    for item in selected:
        feed_versions[item.id] = observe_material(db, item, "feed", material_from_item(item), now)
    db.flush()

    translations = news_translations(db, selected)
    articles_by_id = {a.news.id: a for a in load_articles(db, ordered_ids)}

    sources: list[dict] = []
    for idx, item in enumerate(selected):
        tr = translations.get(item.id)
        raw_url = _safe_url(item.official_url or item.url) or _safe_url(item.url)
        if not raw_url:
            continue
        title = (item.title or "").strip()
        summary = (item.summary or "").strip()
        if not has_material(summary, ""):
            summary = title
        art = articles_by_id.get(item.id)
        mv = feed_versions.get(item.id)
        row = {
            "news_item_id": str(item.id),
            "source_id": str(item.source_id),
            "source_name": item.source.name if item.source else "来源",
            "source_kind": item.source.source_kind if item.source else "media",
            "role": "official_original" if item.source and item.source.source_kind == "official" else "independent_media",
            "url": raw_url,
            "published_at": item.published_at.isoformat() if item.published_at else None,
            "independence_group": f"synth:{idx}:{item.id}",
            "material_id": str(mv.id) if mv else ((art.snapshot.get("material_id") if art else None) or str(item.id)),
            "material_version": mv.sequence if mv else None,
            "material_hash": mv.version_hash if mv else None,
            "permission": {},
            "title": title,
            "title_zh": tr.title_zh if tr and tr.title_zh else None,
            "summary": summary,
        }
        try:
            evidence_candidates(row)
        except AppError:
            continue
        sources.append(row)

    if len(sources) < 2:
        raise AppError("SYNTHESIS_INSUFFICIENT_MATERIAL", "所选新闻缺少可核验的摘要或链接，请换两条带简介的消息再试。", 422)

    # Build a crisp combined Chinese title
    zh_titles = [
        (translations[n.id].title_zh if translations.get(n.id) and translations[n.id].title_zh else n.title)
        for n in selected
    ]
    if body.custom_title and body.custom_title.strip():
        synth_title = body.custom_title.strip()
    else:
        joined = " × ".join(_short_label(t, 15) for t in zh_titles[:2])
        suffix = f" 等 {len(selected)} 条动态" if len(selected) > 2 else ""
        synth_title = f"合流：{joined}{suffix}"

    key_material = {
        "kind": "multi_news_synthesis",
        "news_ids": sorted(str(n.id) for n in selected),
        "focus_question": (body.focus_question or "").strip(),
        "version": SYNTHESIS_VERSION,
    }
    analysis_key = hashlib.sha256(json.dumps(key_material, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    # Reuse existing synthesis event if exact same combination + question was already run
    existing = db.scalar(select(Event).where(Event.analysis_key == analysis_key))
    if existing is not None:
        return {
            "dossier_id": str(existing.analysis_dossier_id) if existing.analysis_dossier_id else None,
            "event_id": str(existing.id),
            "title": existing.title,
            "reused": True,
            "source_count": len(sources),
            "prior_events_count": len((existing.input_snapshot or {}).get("prior_events_context") or []),
        }

    # Create an EventDossier so the fused event appears cleanly in dossiers & 3D canvas
    anchor = selected[0]
    anchor_article = articles_by_id[anchor.id]
    dossier = make_dossier(db, anchor_article)
    dossier.title = synth_title
    dossier.summary_zh = f"由用户自选的 {len(selected)} 条动态合流推演：" + "；".join(_short_label(t, 28) for t in zh_titles)
    db.flush()

    for item in selected:
        exists_link = db.scalar(
            select(DossierArticle).where(DossierArticle.dossier_id == dossier.id, DossierArticle.news_id == item.id)
        )
        if exists_link is None:
            db.add(article_row(dossier, articles_by_id[item.id]))
    db.flush()

    prior = _recall_dossier_prior_events(db, dossier, selected)
    snapshot: dict = {
        "evidence_sources": sources,
        "source_kind": "multiple",
        "source_name": synth_title,
        "domain": anchor.domain or "ai",
        "dossier_id": str(dossier.id),
        "analysis_version": SYNTHESIS_VERSION,
        "comparison": source_comparison(sources),
        "synthesis_mode": "cross_event_convergence",
    }
    if prior:
        snapshot["prior_events_context"] = prior
    from app.services.prediction_tracker import collect_evolution_lessons

    lessons = collect_evolution_lessons(db, domain=anchor.domain, limit=5)["prompt_rules"]
    if lessons:
        snapshot["calibration_lessons"] = lessons
    if body.focus_question and body.focus_question.strip():
        snapshot["focus_question"] = body.focus_question.strip()

    lock_analysis(db, anchor.id)
    if adapter is None:
        if not settings.llm_configured:
            raise AppError("LLM_NOT_CONFIGURED", "请先在左下角配置自己的 AI 模型 API，再启动多条新闻合流推演。", 503)
        adapter = get_model_adapter(settings)

    purpose = f"multi_synth:{dossier.id}:{analysis_key[:16]}"
    with audited_model_call(db, anchor, adapter, settings, request_id=request_id, purpose=purpose):
        output = adapter.analyze(snapshot)
        adapter.telemetry.stage = "grounding_and_persistence"
        db.execute(CONTENTION_LOCK)
        event = persist_event(
            db,
            anchor,
            output,
            provider=settings.llm_provider,
            model_name=settings.llm_model,
            snapshot=snapshot,
            dossier_id=dossier.id,
            analysis_key=analysis_key,
            title_override=synth_title,
        )
        db.commit()

    return {
        "dossier_id": str(dossier.id),
        "event_id": str(event.id),
        "title": event.title,
        "reused": False,
        "source_count": len(sources),
        "prior_events_count": len(prior),
    }
