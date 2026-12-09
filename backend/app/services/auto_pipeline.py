"""Lightweight background auto-pipeline: periodic direct RSS sync + zh translation + dossier clustering."""
from __future__ import annotations

import asyncio
import logging
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import session_scope
from app.models import Source, utcnow
from app.services.auto_dossier import auto_cluster_dossiers
from app.services.ingestion import ingest_source
from app.services.llm_byok import auto_analyze_high_signal_news
from app.services.llm_translate import translate_news_batch
from app.services.local_worker_llm import resolve_worker_llm_settings
from app.services.prediction_tracker import run_due_prediction_checks

logger = logging.getLogger("futurelens.auto_pipeline")

_lock = threading.Lock()
_state: dict = {
    "enabled": True,
    "running": False,
    "interval_minutes": 30,
    "last_run_at": None,
    "next_run_at": None,
    "last_result": None,
    "last_error": None,
}
_bg_task: asyncio.Task | None = None


def get_auto_pipeline_status(settings: Settings | None = None) -> dict:
    cfg = settings or get_settings()
    with _lock:
        return {
            "enabled": bool(_state["enabled"] and cfg.auto_sync_interval_minutes > 0),
            "configured_interval_minutes": cfg.auto_sync_interval_minutes,
            "running": _state["running"],
            "last_run_at": _state["last_run_at"],
            "next_run_at": _state["next_run_at"],
            "last_result": _state["last_result"],
            "last_error": _state["last_error"],
        }


def set_auto_pipeline_enabled(enabled: bool, settings: Settings | None = None) -> dict:
    with _lock:
        _state["enabled"] = bool(enabled)
        if not enabled:
            _state["next_run_at"] = None
    return get_auto_pipeline_status(settings)


def run_auto_pipeline_once(
    db: Session,
    settings: Settings,
    *,
    translate_limit: int = 20,
) -> dict:
    """Execute one full refresh cycle: ingest direct RSS feeds -> batch translate -> cluster multi-source dossiers."""
    with _lock:
        if _state["running"]:
            return {"skipped": True, "reason": "already_running", **get_auto_pipeline_status(settings)}
        _state["running"] = True
        _state["last_error"] = None

    started = utcnow()
    inserted_total = 0
    sources_ok = 0
    sources_failed = 0
    translated_count = 0
    dossiers_created = 0

    try:
        sources = list(
            db.scalars(
                select(Source)
                .where(
                    Source.enabled.is_(True),
                    Source.adapter_type == "rss",
                    Source.source_kind != "aggregator",
                )
                .order_by(Source.name)
            ).all()
        )
        for src in sources:
            try:
                res = ingest_source(db, src, settings)
                inserted_total += res.inserted
                sources_ok += 1
            except Exception as exc:
                sources_failed += 1
                logger.warning("auto_pipeline ingest failed for %s: %s", src.name, type(exc).__name__)

        worker_settings, worker_opts = resolve_worker_llm_settings(settings)

        if worker_settings.llm_configured and worker_opts.get("auto_translate", True) and translate_limit > 0:
            try:
                tr = translate_news_batch(db, worker_settings, limit=translate_limit, exclude_aggregators=True)
                translated_count = tr.get("translated", 0)
            except Exception as exc:
                logger.warning("auto_pipeline translate skipped/failed: %s", type(exc).__name__)

        try:
            cl = auto_cluster_dossiers(db, days=7, min_cluster_size=2)
            dossiers_created = cl.get("dossiers_created", 0)
        except Exception as exc:
            logger.warning("auto_pipeline clustering failed: %s", type(exc).__name__)

        analyzed_count = 0
        if worker_settings.llm_configured and worker_opts.get("auto_analyze_top", False):
            try:
                an = auto_analyze_high_signal_news(
                    db,
                    worker_settings,
                    max_items=2,
                    domain="all",
                    min_summary_chars=40,
                    dry_run=False,
                )
                analyzed_count = int(an.get("analyzed_count", 0))
            except Exception as exc:
                logger.warning("auto_pipeline auto-analyze failed: %s", type(exc).__name__)

        checks_verified = 0
        try:
            chk = run_due_prediction_checks(db, worker_settings, limit=6)
            checks_verified = chk.get("checked", 0)
        except Exception as exc:
            logger.warning("auto_pipeline prediction checks failed: %s", type(exc).__name__)

        summary = {
            "sources_scanned": len(sources),
            "sources_ok": sources_ok,
            "sources_failed": sources_failed,
            "inserted": inserted_total,
            "translated": translated_count,
            "analyzed": analyzed_count,
            "dossiers_created": dossiers_created,
            "checks_verified": checks_verified,
            "using_local_worker": bool(worker_opts.get("using_local_worker")),
            "finished_at": utcnow().isoformat(),
        }
        with _lock:
            _state["last_run_at"] = started.isoformat()
            _state["last_result"] = summary
            if _state["enabled"] and settings.auto_sync_interval_minutes > 0:
                _state["next_run_at"] = (
                    datetime.now(timezone.utc) + timedelta(minutes=settings.auto_sync_interval_minutes)
                ).isoformat()
        return summary
    except Exception as exc:
        with _lock:
            _state["last_error"] = str(exc)[:240]
        raise
    finally:
        with _lock:
            _state["running"] = False


async def _background_loop() -> None:
    # Delay initial background tick so server startup stays instantaneous
    await asyncio.sleep(25)
    while True:
        settings = get_settings()
        interval = settings.auto_sync_interval_minutes
        if interval <= 0:
            return
        with _lock:
            enabled = _state["enabled"]
            _state["interval_minutes"] = interval
            if enabled:
                _state["next_run_at"] = (datetime.now(timezone.utc) + timedelta(minutes=interval)).isoformat()
        if enabled:
            try:
                def _run_sync():
                    with session_scope() as db:
                        return run_auto_pipeline_once(db, settings, translate_limit=20)

                await asyncio.to_thread(_run_sync)
            except Exception as exc:
                logger.warning("auto_pipeline cycle error: %s", type(exc).__name__)
        await asyncio.sleep(max(60, interval * 60))


def start_auto_pipeline_task() -> None:
    global _bg_task
    settings = get_settings()
    if settings.auto_sync_interval_minutes <= 0:
        return
    if _bg_task is None or _bg_task.done():
        _bg_task = asyncio.create_task(_background_loop())


async def stop_auto_pipeline_task() -> None:
    global _bg_task
    if _bg_task is not None and not _bg_task.done():
        _bg_task.cancel()
        try:
            await _bg_task
        except asyncio.CancelledError:
            pass
    _bg_task = None
