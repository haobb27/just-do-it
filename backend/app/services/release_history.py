"""Register reviewed release archive cohorts in the existing M4 backtest service."""

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone

from pydantic import AwareDatetime, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.forecast_schemas import ArchiveProvenance, ArchiveRelease, BacktestOut, DatasetCreate, DatasetOut
from app.models import ForecastBacktest, ForecastDataset, Source, utcnow
from app.release_catalog import TRANSFORMERS, VLLM
from app.schemas import StrictModel
from app.services.forecast_datasets import create_dataset, dataset_out, run_backtest

ARCHIVE_PROJECTS = {"vllm-stable-30d-2025-v1": VLLM, "transformers-stable-30d-2025-v1": TRANSFORMERS}
START = datetime(2025, 1, 1, tzinfo=timezone.utc)
WINDOW = timedelta(days=30)
REFERENCE_COUNT = 6
HOLDOUT_COUNT = 6
END = START + (REFERENCE_COUNT + HOLDOUT_COUNT) * WINDOW
EVALUATION_CUTOFF = END + timedelta(days=1)
PUBLICATION_LAG = timedelta(days=1)
THRESHOLD = 2


class ArchivePage(StrictModel):
    page: int
    url: str
    http: int
    records: int = Field(ge=0, le=100)
    rate_remaining: str | None


class CheckedLink(StrictModel):
    url: str
    http: int


class ReleaseSnapshot(StrictModel):
    protocol: str
    collected_at: AwareDatetime
    origin: str
    pages: list[ArchivePage] = Field(min_length=1, max_length=8)
    stable_releases: list[ArchiveRelease] = Field(min_length=1, max_length=800)
    verified_link: CheckedLink


def archive_cases(snapshot: ReleaseSnapshot, now: datetime) -> tuple[ArchiveProvenance, list[dict]]:
    project = ARCHIVE_PROJECTS.get(snapshot.protocol)
    if project is None or snapshot.origin != project.api or not END <= snapshot.collected_at <= now:
        raise ValueError("Archive protocol, origin or collection time is inconsistent.")
    for index, page in enumerate(snapshot.pages, start=1):
        if (
            page.page != index or page.url != f"{project.api}?per_page=100&page={index}"
            or page.http != 200 or (index < len(snapshot.pages) and page.records != 100)
        ):
            raise ValueError("Archive page metadata is inconsistent.")
    releases = sorted(snapshot.stable_releases, key=lambda row: (row.published_at, row.id))
    if (
        len(releases) != len({row.id for row in releases})
        or len(releases) != len({row.tag_name for row in releases})
        or len(releases) > sum(page.records for page in snapshot.pages)
    ):
        raise ValueError("Archive release IDs/tags or page counts are inconsistent.")
    if snapshot.verified_link.http != 200 or snapshot.verified_link.url not in {str(row.html_url) for row in releases}:
        raise ValueError("The sampled publisher link was not verified.")
    for row in releases:
        if (
            not START <= row.published_at < END
            or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", row.tag_name)
            or str(row.html_url) != f"{project.page}/tag/{row.tag_name}"
            or str(row.url) != f"{project.api}/{row.id}"
        ):
            raise ValueError("Release tag, time or original evidence URL is inconsistent.")
    content = json.dumps([row.model_dump(mode="json") for row in releases], sort_keys=True)
    version = f"{snapshot.protocol}-{hashlib.sha256(content.encode()).hexdigest()[:16]}"
    provenance = ArchiveProvenance(
        version=version, protocol=snapshot.protocol, publisher_url=project.page, source_url=project.api,
        collected_at=snapshot.collected_at, release_count=len(releases),
        reference_count=REFERENCE_COUNT, holdout_count=HOLDOUT_COUNT,
        availability_rule="按官方 published_at 归入 UTC 的 30 日窗口；窗口结束 24 小时后才允许作为回放参考。"
        "这是保守回放规则，官方当前档案未提供逐日快照。",
    )
    cases = []
    for index in range(REFERENCE_COUNT + HOLDOUT_COUNT):
        start = START + index * WINDOW
        end = start + WINDOW
        tags = [row.tag_name for row in releases if start <= row.published_at < end]
        cases.append({
            "case_id": f"{snapshot.protocol}-{index + 1:02d}",
            "role": "reference" if index < REFERENCE_COUNT else "holdout",
            "report_url": project.api,
            "excerpt": f"官方发布档案包含 {len(tags)} 个符合条件的记录（{', '.join(tags) or '无符合记录'}）。",
            "period_start": start,
            "period_end": end,
            "available_at": end + PUBLICATION_LAG,
            "value": len(tags),
        })
    return provenance, cases


def register_archive(db: Session, snapshot: ReleaseSnapshot) -> tuple[DatasetOut, BacktestOut]:
    provenance, cases = archive_cases(snapshot, utcnow())
    db.execute(text("SELECT pg_advisory_xact_lock(710012)"))
    dataset = db.scalar(select(ForecastDataset).where(
        ForecastDataset.data["archive"]["version"].astext == provenance.version,
    ))
    if dataset is None:
        project = ARCHIVE_PROJECTS[snapshot.protocol]
        source = db.scalar(select(Source).where(
            Source.adapter_type == "release_archive", Source.website_url == project.api, Source.source_kind == "official",
        ))
        if source is None:
            raise ValueError("Initialize the official archive source before registration.")
        metric = f"{project.label} 正式稳定版发布"
        registered = create_dataset(db, DatasetCreate(
            name=f"{metric} · 2025 历史回放",
            source_id=source.id,
            is_demo=False,
            rule={"metric": metric, "unit": "次", "threshold": THRESHOLD, "window_days": WINDOW.days},
            cases=cases,
        ))
        dataset = db.get(ForecastDataset, registered.id)
        dataset.data = {
            **dataset.data,
            "archive": provenance.model_dump(mode="json"),
            "archive_releases": [
                row.model_dump(mode="json")
                for row in sorted(snapshot.stable_releases, key=lambda row: (row.published_at, row.id))
            ],
        }
    prior = db.scalar(select(ForecastBacktest).where(
        ForecastBacktest.dataset_id == dataset.id,
        ForecastBacktest.data["cutoff"].astext == EVALUATION_CUTOFF.isoformat().replace("+00:00", "Z"),
    ).order_by(ForecastBacktest.created_at, ForecastBacktest.id))
    result = BacktestOut.model_validate(prior.data) if prior else run_backtest(db, dataset, EVALUATION_CUTOFF)
    return dataset_out(dataset), result
