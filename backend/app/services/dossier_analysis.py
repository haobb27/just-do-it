"""Run the existing analysis pipeline on licensed, reviewed dossier evidence."""
import hashlib
import json
from types import SimpleNamespace
from uuid import UUID

from sqlalchemy import func, select

from app.adapters.llm import PROMPT_VERSION, get_model_adapter
from app.config import Settings
from app.dossier_models import EventDossier, NewsMatch
from app.errors import AppError
from app.evidence import evidence_candidates
from app.global_sources import catalog_source
from app.models import Event, ModelCall, NewsItem
from app.provenance_models import NewsMaterialVersion
from app.services.analysis import audited_model_call, lock_analysis, persist_event
from app.services.dossier_audit import visible_members
from app.services.dossier_facts import compare, facts
from app.services.dossiers import CONTENTION_LOCK
from app.services.reading import has_material

ANALYSIS_VERSION = f"{PROMPT_VERSION}/dossier-v1"
SOURCE_KINDS = {"official_original": "official", "independent_media": "publisher",
                "independent_research": "research"}


def approved_version(db, pinned, info, grants):
    # A later capture needs a separate grant for the same article, URL and original publication.
    # The dossier's editorial snapshot itself is left untouched.
    return db.scalar(select(NewsMaterialVersion).where(
        NewsMaterialVersion.news_id == pinned.news_id,
        NewsMaterialVersion.capture_kind == "feed",
        NewsMaterialVersion.sequence >= pinned.sequence,
        NewsMaterialVersion.id.in_(grants),
        NewsMaterialVersion.payload["material"]["url"].as_string() == info["url"],
        NewsMaterialVersion.payload["material"]["published_at"].as_string() == info["published_at"],
    ).order_by(NewsMaterialVersion.sequence.desc()).limit(1))


def prepare(db, dossier_id, settings):
    dossier = db.get(EventDossier, dossier_id)
    members = visible_members(db, dossier_id) if dossier else []
    if not members:
        raise AppError("DOSSIER_NOT_FOUND", "未找到可用的事件档案。", 404)
    sources, excluded, groups, urls = [], [], set(), set()
    for member in sorted(members, key=lambda member: (member.origin or "", member.news_id)):
        info = member.snapshot
        reason = {"news_id": member.news_id, "source_name": info["source"], "role": member.role}
        if member.candidate_id and db.get(NewsMatch, member.candidate_id).status != "confirmed":
            excluded.append(dict(reason, code="unconfirmed"))
            continue
        kind = SOURCE_KINDS.get(member.role)
        if not kind or not member.origin:
            excluded.append(dict(reason, code="non_independent"))
            continue
        news = db.get(NewsItem, member.news_id)
        catalog = catalog_source(news.source)
        material_id = UUID(info["material_id"]) if info.get("material_id") else None
        version = db.get(NewsMaterialVersion, material_id) if material_id else None
        if news.is_demo or not version or version.news_id != news.id or not info.get("published_at"):
            excluded.append(dict(reason, code="unverified_material"))
            continue
        if settings.dossier_evidence_grants and (not catalog or catalog.policy()["model_analysis"]):
            version = approved_version(db, version, info, settings.dossier_evidence_grants)
        else:
            version = None
        if version is None:
            excluded.append(dict(reason, code="approval_required"))
            continue
        material_id = version.id
        grant = settings.dossier_evidence_grants[material_id]
        original = version.payload["material"]
        summary = original.get("summary") or ""
        if (not has_material(summary) or original.get("url") != info["url"]
                or original.get("published_at") != info["published_at"]):
            excluded.append(dict(reason, code="insufficient_material"))
            continue
        if member.origin in groups or version.canonical_url in urls:
            excluded.append(dict(reason, code="duplicate_origin"))
            continue
        # Bound prompt size. These are substrings of the exact licensed version.
        row = dict(news_item_id=str(news.id), source_id=str(news.source_id), source_name=info["source"],
                   source_kind=kind, role=member.role, url=original["url"], published_at=info["published_at"],
                   material_id=str(material_id), material_version=version.sequence, material_hash=version.version_hash,
                   independence_group=member.origin, permission=grant.model_dump(mode="json"),
                   summary=summary[:1000])
        if grant.include_title and original.get("title"):
            row["title"] = original["title"][:500]
        try:
            evidence_candidates(row)
        except AppError:
            excluded.append(dict(reason, code="unverified_material"))
            continue
        if len(sources) == 8:
            excluded.append(dict(reason, code="input_limit"))
            continue
        sources.append(row)
        groups.add(member.origin)
        if version.canonical_url:
            urls.add(version.canonical_url)
        urls.add(original["url"])
    key = None
    snapshot = None
    if len(sources) >= 2:
        snapshot = dict(evidence_sources=sources, source_kind="multiple", source_name="已审阅的多来源事件档案",
                        domain=dossier.category, dossier_id=str(dossier.id), analysis_version=ANALYSIS_VERSION)
        config = dict(provider=settings.llm_provider, model=settings.llm_model, max_tokens=settings.llm_max_tokens)
        key = hashlib.sha256(json.dumps([snapshot, config], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return dossier, sources, excluded, key, snapshot


def source_comparison(sources):
    # Run the existing conservative comparison on the permission-filtered, frozen passages only.
    articles = [
        SimpleNamespace(news_id=row["news_item_id"], role=row["role"], origin=row["independence_group"],
                        snapshot=dict(row, source=row["source_name"], facts=list(facts({
                            "title": row.get("title", ""), "summary": row["summary"],
                        }))))
        for row in sources
    ]
    comparison = compare(articles)
    return {name: comparison[name] for name in ("common", "conflicts")}


def purpose(dossier_id, key):
    return f"dossier_analysis:{dossier_id}:{key}"


def find_current(db, dossier_id, key):
    if key:
        return db.scalar(select(Event).where(Event.analysis_dossier_id == dossier_id, Event.analysis_key == key))


def available(settings: Settings):
    return (settings.dossier_analysis_enabled and settings.llm_provider == "local-llama"
            and settings.llm_configured)


def status(db, dossier_id, settings):
    _, sources, excluded, key, _ = prepare(db, dossier_id, settings)
    versions = db.scalars(select(Event).where(Event.analysis_dossier_id == dossier_id)
                          .order_by(Event.created_at.desc(), Event.id)).all()
    current = next((item for item in versions if item.analysis_key == key), None)
    call = db.scalar(select(ModelCall).where(ModelCall.diagnostic["purpose"].as_string() == purpose(dossier_id, key))
                     .order_by(ModelCall.started_at.desc(), ModelCall.id).limit(1)) if key else None
    running = call and call.status == "running"
    budget_exhausted = available(settings) and (
        db.scalar(select(func.count()).select_from(ModelCall)) >= settings.llm_max_calls
    )
    if current:
        state = "completed"
    elif running:
        state = "running"
    elif not key:
        state = "insufficient_material"
    elif not available(settings) or budget_exhausted:
        state = "model_unavailable"
    elif call and call.error_code in {"LLM_NETWORK_ERROR", "LLM_CONFIG_INVALID", "LLM_NOT_CONFIGURED"}:
        state = "model_unavailable"
    elif call and call.status in {"failed", "interrupted"}:
        state = "evidence_failed" if (call.error_code or "").startswith(("ANALYSIS_UNGROUNDED", "ANALYSIS_FALSE",
                                                                        "ANALYSIS_UNVERIFIED", "ANALYSIS_CONFIRMED")) else "failed"
    else:
        state = "not_started"
    return dict(state=state, can_start=bool(key and not current and not running and available(settings) and not budget_exhausted),
                event_id=current.id if current else None, started_at=call.started_at if running else None,
                error_code=call.error_code if call and call.status in {"failed", "interrupted"} else
                "LLM_CALL_LIMIT_REACHED" if budget_exhausted and not current and key else None,
                versions=[dict(event_id=item.id, created_at=item.created_at, model=item.model_name) for item in versions],
                sources=[{k: v for k, v in row.items() if k not in {"title", "summary"}} for row in sources],
                excluded=excluded)


def run(db, dossier_id, settings, request_id):
    dossier, _, _, key, snapshot = prepare(db, dossier_id, settings)
    if not key:
        raise AppError("DOSSIER_INSUFFICIENT_MATERIAL", "至少需要两组有明确使用许可且含实质原文的独立资料。", 422)
    news = db.get(NewsItem, dossier.anchor_news_id)
    lock_analysis(db, news.id)
    existing = find_current(db, dossier_id, key)
    if existing:
        return dict(event_id=existing.id, reused=True)
    if not available(settings):
        raise AppError("DOSSIER_MODEL_UNAVAILABLE", "多来源分析需启用经授权的本地模型。", 503)
    adapter = get_model_adapter(settings)
    with audited_model_call(db, news, adapter, settings, request_id=request_id, purpose=purpose(dossier_id, key)):
        output = adapter.analyze(snapshot)
        adapter.telemetry.stage = "grounding_and_persistence"
        db.execute(CONTENTION_LOCK)
        if prepare(db, dossier_id, settings)[3] != key:
            raise AppError("DOSSIER_MATERIAL_CHANGED", "分析期间证据发生变化。请重新核对资料。", 409)
        event = persist_event(db, news, output, provider=settings.llm_provider, model_name=settings.llm_model,
                              snapshot=dict(snapshot, comparison=source_comparison(snapshot["evidence_sources"])), dossier_id=dossier_id, analysis_key=key)
    return dict(event_id=event.id, reused=False)
