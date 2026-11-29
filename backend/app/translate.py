"""Populate the presentation cache without changing source records or calling paid providers."""

import argparse
import json
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from time import sleep

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.adapters.local_translation import LocalTranslator, TranslationError
from app.database import get_engine
from app.global_sources import catalog_source
from app.models import Event, ForecastDataset, NewsItem, utcnow
from app.provenance_models import NewsMaterialVersion
from app.services.reading import page_passage
from app.services.translations import Task, cache_rows, dataset_texts, event_texts, language, news_tasks
from app.translation_models import TranslationCache

RELEASE_TITLE = re.compile(r"[\w][\w .+/_-]* v\d+(?:\.\d+)+(?:[-+][\w.-]+)?", re.ASCII)


def render(task: Task, translate: Callable[[str], str]) -> dict[str, str]:
    result = {}
    for field, value in task.values.items():
        if field == "title_zh" and task.software_release and RELEASE_TITLE.fullmatch(value):
            result[field] = f"{value} 版本发布"
        else:
            result[field] = translate(value) if language(value) == "en" else value
    return result


def pending_tasks(db: Session, *, global_only: bool = False) -> tuple[list[Task], list[Task]]:
    news = [task for item in db.scalars(select(NewsItem).order_by(NewsItem.fetched_at.desc(), NewsItem.id))
            if not global_only or catalog_source(item.source) for task in news_tasks(item)]
    if global_only:
        return news, []
    texts = set()
    for item in db.scalars(select(NewsItem).where(NewsItem.id.in_(select(NewsMaterialVersion.news_id)
                                 .where(NewsMaterialVersion.capture_kind == "page")))):
        texts.update(page_passage(db, item).get("page_excerpt", "").splitlines())
    for item in db.scalars(select(Event)):
        texts.update(event_texts(db, item))
    for item in db.scalars(select(ForecastDataset)):
        texts.update(dataset_texts(db, item))
    return news, [Task({"text": value}) for value in sorted(texts)]


def record_attempt(db: Session, task: Task, method: str, status: str, output: dict) -> None:
    previous = db.get(TranslationCache, task.key, with_for_update=True)
    content = dict(output)
    if previous:
        history = list(previous.content.get("prior_failures", []))
        if previous.status == "failed":
            error = previous.content["error"]
            if not any(item["method"] == previous.method and item["error"] == error for item in history):
                history.append({"status": "failed", "method": previous.method, "error": error,
                                "updated_at": previous.updated_at.isoformat()})
        if history:
            content["prior_failures"] = history
        previous.status = status
        previous.method = method
        previous.content = content
        previous.updated_at = utcnow()
    else:
        db.execute(insert(TranslationCache).values(
            key=task.key, news_id=task.news_id, source_hash=task.source_hash, source_language="en",
            status=status, method=method, content=content, updated_at=utcnow(),
        ).on_conflict_do_nothing(index_elements=[TranslationCache.key]))


def run_batch(db: Session, translate: Callable[[str], str], method: str, limit: int, *, retry_failed: bool = False, global_only: bool = False):
    news, analysis = pending_tasks(db, global_only=global_only)
    candidates = [task for task in (*news, *analysis) if task.language == "en"]
    existing = cache_rows(db, candidates)
    statuses = {key: row.status for key, row in existing.items()}
    selected = [task for task in candidates if task.key not in statuses
                or (retry_failed and statuses[task.key] == "failed")]
    db.commit()
    failures = Counter()
    for task in selected[:limit]:
        try:
            output = render(task, translate)
            status = "translated"
        except TranslationError as exc:
            failures[str(exc)] += 1
            status, output = "failed", {"error": str(exc)}
        except RuntimeError:
            failures["local_inference_failed"] += 1
            status, output = "failed", {"error": "local_inference_failed"}
        record_attempt(db, task, method, status, output)
        db.commit()
        statuses[task.key] = status
    return {"news_total": len(news), "news": dict(Counter(
        statuses.get(task.key, {"zh": "original_zh", "und": "unsupported"}.get(task.language, "pending")) for task in news
    )), "analysis": dict(Counter(statuses.get(task.key, "pending") for task in analysis)), "attempt_errors": dict(failures)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument("--threads", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--limit", type=int, choices=range(1, 1001), default=250, metavar="1..1000")
    parser.add_argument("--interval", type=int, default=0, help="Scan for newly saved or edited content each N seconds.")
    parser.add_argument("--global-only", action="store_true", help="Only translate the reviewed global-source pilot.")
    parser.add_argument("--retry-failed", action="store_true", help="Retry failed entries in a single run.")
    args = parser.parse_args()
    if args.interval < 0 or (args.interval and (args.interval < 15 or args.retry_failed)):
        parser.error("--interval requires at least 15 seconds and cannot be used with --retry-failed")
    translator = LocalTranslator(args.model_dir, args.threads)
    with get_engine().connect() as lock:
        acquired = lock.scalar(text("SELECT pg_try_advisory_lock(710020)"))
        lock.commit()
        if not acquired:
            parser.exit(1, "Another translation worker is active for this database.\n")
        try:
            while True:
                with Session(get_engine()) as db:
                    print(json.dumps(run_batch(db, translator, translator.method, args.limit, retry_failed=args.retry_failed, global_only=args.global_only)), flush=True)
                if not args.interval:
                    break
                sleep(args.interval)
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(710020)"))
            lock.commit()


if __name__ == "__main__":
    main()
