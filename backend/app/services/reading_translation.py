from functools import lru_cache
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.adapters.local_translation import LocalTranslator, TranslationError
from app.errors import AppError
from app.global_sources import catalog_source
from app.models import NewsItem
from app.services.reading import page_passage
from app.services.translations import Task, cache_rows, news_tasks
from app.translate import record_attempt, render


@lru_cache(maxsize=1)
def translator(directory: Path):
    return LocalTranslator(directory, 4)


def translate_reading(db: Session, news: NewsItem, directory: Path | None) -> None:
    policy = catalog_source(news.source)
    if policy and not policy.translate:
        raise AppError("SOURCE_TRANSLATION_RESTRICTED", "该来源只登记原始资料与链接。", 403)
    if not directory or not directory.is_dir():
        raise AppError("TRANSLATOR_UNAVAILABLE", "本机尚未配置离线翻译文件。", 503)
    # A single worker protects CPU capacity and serializes concurrent manual requests.
    if not db.scalar(text("SELECT pg_try_advisory_xact_lock(710020)")):
        raise AppError("TRANSLATOR_BUSY", "本机译文正在生成，请稍后刷新。", 409)
    tasks = [*news_tasks(news), *(Task({"text": line}) for line in
             page_passage(db, news).get("page_excerpt", "").splitlines())]
    cached = cache_rows(db, tasks)
    for task in tasks:
        if task.language != "en" or (task.key in cached and cached[task.key].status == "translated"):
            continue
        try:
            engine = translator(directory)
        except (ImportError, OSError, RuntimeError) as exc:
            raise AppError("TRANSLATOR_UNAVAILABLE", "本地翻译运行库或模型文件不可用。", 503) from exc
        try:
            output = render(task, engine)
            record_attempt(db, task, engine.method, "translated", output)
        except TranslationError as exc:
            record_attempt(db, task, engine.method, "failed", {"error": str(exc)})
    db.commit()
