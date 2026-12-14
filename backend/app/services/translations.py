import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.event_candidate_models import EventLinkCandidate
from app.global_sources import catalog_source
from app.models import (
    Event,
    Forecast,
    ForecastBacktest,
    ForecastDataset,
    ForecastOutcome,
    ForecastReview,
    ForecastVersion,
    ImpactDetail,
    ImpactRelation,
    NewsItem,
    Scenario,
)
from app.services.event_candidates import for_event as candidates_for_event
from app.services.event_links import list_event_links
from app.translation_models import NewsTranslationOut, TextTranslationsOut, TranslationCache

HAN = re.compile(r"[\u3400-\u9fff]")
WORDS = re.compile(r"[A-Za-z]+")
OTHER_SCRIPT = re.compile(r"[\u0400-\u052f\u0600-\u06ff\u0900-\u097f\u3040-\u30ff\uac00-\ud7af]")
TEXT_FIELDS = frozenset({
    "summary", "title", "description", "name", "target", "reasoning", "uncertainties", "quote",
    "question", "metric", "note", "reason", "rationale", "assumptions", "inclusion_rule", "limitations",
    "selection_rule", "exclusion_rule", "sample_selection", "split_policy", "event_title",
    "basis", "interpretation", "availability_rule", "excerpt",
})


def digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def language(value: str) -> str:
    other = OTHER_SCRIPT.findall(value)
    words = WORDS.findall(value)
    han = HAN.findall(value)
    if other and len(other) > len(words) + len(han):
        return "und"
    if han and len(han) >= len(words):
        return "zh"
    if words:
        return "en"
    return "zh" if han else "und"


@dataclass(frozen=True)
class Task:
    values: dict[str, str]
    news_id: UUID | None = None
    software_release: bool = False

    @property
    def source_hash(self) -> str:
        return digest(json.dumps(self.values, sort_keys=True, ensure_ascii=False))

    @property
    def key(self) -> str:
        return digest(f"{self.news_id or 'text'}:zh-CN:{self.source_hash}")

    @property
    def language(self) -> str:
        languages = {language(value) for value in self.values.values() if value.strip()}
        return "und" if "und" in languages else "en" if "en" in languages else "zh"


def news_task(news: NewsItem) -> Task:
    return Task({"title_zh": news.title, "summary_zh": news.summary}, news.id, news.source_category == "software_release")


def news_tasks(news: NewsItem) -> list[Task]:
    task = news_task(news)
    policy = catalog_source(news.source)
    if not policy:
        return [task]
    if not policy.translate:
        return []
    return [Task({key: value}, news.id) for key, value in task.values.items() if value.strip()]


def collect(value, field: str = "") -> Iterator[str]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from collect(item, key)
    elif isinstance(value, list):
        for item in value:
            yield from collect(item, field)
    elif isinstance(value, str) and field in TEXT_FIELDS and len(WORDS.findall(value)) >= 2 and language(value) == "en":
        yield value


def event_texts(db: Session, event: Event) -> Iterator[str]:
    candidate_titles = candidates_for_event(event.id).with_only_columns(
        EventLinkCandidate.snapshot["source"]["title"].as_string(),
        EventLinkCandidate.snapshot["target"]["title"].as_string(),
    )
    for titles in db.execute(candidate_titles):
        yield from collect({"title": list(titles)})
    yield from collect([link.model_dump(mode="json") for link in list_event_links(db, event)])
    yield from collect({"title": event.title, "summary": event.summary, "analysis": event.analysis_json})
    for impact, detail in db.execute(
        select(ImpactRelation, ImpactDetail).outerjoin(ImpactDetail).where(ImpactRelation.event_id == event.id)
    ):
        yield from collect({"target": impact.target, "description": impact.description})
        if detail:
            yield from collect({"reasoning": detail.reasoning, "uncertainties": detail.uncertainties})
    for scenario in db.scalars(select(Scenario).where(Scenario.event_id == event.id)):
        yield from collect({"name": scenario.name, "assumptions": scenario.assumptions,
                            "baseline": scenario.baseline_snapshot, "result": scenario.result})
    for forecast in db.scalars(select(Forecast).where(Forecast.event_id == event.id)):
        yield from collect(forecast.definition)
        for model in (ForecastVersion, ForecastReview):
            for data in db.scalars(select(model.data).where(model.forecast_id == forecast.id)):
                yield from collect(data)
        for rationale in db.scalars(select(ForecastOutcome.rationale).where(ForecastOutcome.forecast_id == forecast.id)):
            yield from collect(rationale, "rationale")


def dataset_texts(db: Session, dataset: ForecastDataset) -> Iterator[str]:
    yield from collect({"name": dataset.name, "data": dataset.data})
    for data in db.scalars(select(ForecastBacktest.data).where(ForecastBacktest.dataset_id == dataset.id)):
        yield from collect(data)


def cache_rows(db: Session, tasks: Iterable[Task]) -> dict[str, TranslationCache]:
    keys = list({task.key for task in tasks})
    rows: dict[str, TranslationCache] = {}
    for offset in range(0, len(keys), 1000):
        rows.update({row.key: row for row in db.scalars(select(TranslationCache).where(
            TranslationCache.key.in_(keys[offset:offset + 1000])
        ))})
    return rows


def news_translations(db: Session, items: Iterable[NewsItem]) -> dict[UUID, NewsTranslationOut]:
    by_id = {news.id: (news_task(news), news_tasks(news)) for news in items}
    rows = cache_rows(db, (task for base, parts in by_id.values() for task in (base, *parts)))
    result = {}
    for base, parts in by_id.values():
        if parts != [base]:
            statuses, values, translated = {}, {}, []
            for part in parts:
                field = next(iter(part.values))
                row = rows.get(part.key)
                statuses[field] = row.status if row else {"zh": "original_zh", "und": "unsupported"}.get(part.language, "pending")
                if row and row.status == "translated":
                    values[field] = row.content[field]
                    translated.append(row)
            state = statuses.get("title_zh", "unsupported")
            latest = max(translated, key=lambda row: row.updated_at) if translated else None
            result[base.news_id] = NewsTranslationOut(source_language=base.language, source_hash=base.source_hash,
                status=state, title_status=state, summary_status=statuses.get("summary_zh", "missing"),
                method=latest.method if latest else None, updated_at=latest.updated_at if latest else None, **values)
            continue
        task = base
        row = rows.get(task.key)
        source = task.language
        status = row.status if row else {"zh": "original_zh", "und": "unsupported"}.get(source, "pending")
        result[task.news_id] = NewsTranslationOut(
            source_language=source, source_hash=task.source_hash, status=status,
            method=row.method if row else None, updated_at=row.updated_at if row else None,
            **(row.content if row and row.status == "translated" else {}),
        )
    return result


def text_translations(db: Session, originals: Iterable[str]) -> TextTranslationsOut:
    tasks = {value: Task({"text": value}) for value in originals}
    rows = cache_rows(db, tasks.values())
    translated = {}
    failed = 0
    for value, task in tasks.items():
        row = rows.get(task.key)
        if row and row.status == "translated":
            translated[value] = row.content["text"]
        elif row:
            failed += 1
    return TextTranslationsOut(translated=translated, pending=len(tasks) - len(rows), failed=failed)
