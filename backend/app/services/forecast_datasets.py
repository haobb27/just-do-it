from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.errors import AppError
from app.forecast_schemas import (
    BacktestOut,
    BacktestRow,
    DatasetCreate,
    DatasetOut,
    DatasetSummary,
    ForecastRule,
    HistoricalCase,
    OfficialReport,
)
from app.models import ForecastBacktest, ForecastDataset, Source, utcnow
from app.services.forecast_rules import (
    MODEL_VERSION,
    brier_score,
    has_overlapping_windows,
    reference_frequency,
)


def find_dataset(db: Session, dataset_id: UUID) -> ForecastDataset:
    dataset = db.get(ForecastDataset, dataset_id)
    if dataset is None:
        raise AppError("FORECAST_DATASET_NOT_FOUND", "没有找到预测数据集。", 404)
    return dataset


def source_for_forecast(db: Session, source_id: UUID, is_demo: bool) -> Source:
    source = db.get(Source, source_id)
    expected = "demo" if is_demo else "official"
    if source is None or source.source_kind != expected:
        raise AppError("FORECAST_SOURCE_INVALID", "真实预测须选择已登记的官方来源，演示预测使用自编资料来源。", 422)
    return source


def validate_report(report: OfficialReport, website: str, now: datetime) -> None:
    url = report.report_url
    if (
        url.scheme != "https" or url.host != urlsplit(website).hostname
        or url.username is not None or url.password is not None or url.port not in {None, 443}
    ):
        raise AppError("FORECAST_REPORT_SOURCE_MISMATCH", "验证资料须位于所选来源站点的 HTTPS 地址。", 422)
    if report.available_at > now:
        raise AppError("FORECAST_REPORT_FROM_FUTURE", "资料公开时间晚于当前时间。", 422)


def dataset_summary(item: ForecastDataset) -> DatasetSummary:
    return DatasetSummary(id=item.id, name=item.name, source_id=item.source_id, is_demo=item.is_demo,
                          source_name=item.data["source_name"], rule=item.data["rule"], archive=item.data.get("archive"),
                          created_at=item.created_at.astimezone(timezone.utc))


def dataset_out(item: ForecastDataset) -> DatasetOut:
    return DatasetOut(
        **dataset_summary(item).model_dump(), cases=item.data["cases"], archive_releases=item.data.get("archive_releases", []),
    )


def create_dataset(db: Session, body: DatasetCreate) -> DatasetOut:
    source = source_for_forecast(db, body.source_id, body.is_demo)
    now = utcnow()
    window = timedelta(days=body.rule.window_days)
    if len({case.case_id for case in body.cases}) != len(body.cases) or len({
        (case.period_start, case.period_end) for case in body.cases
    }) != len(body.cases):
        raise AppError("FORECAST_DUPLICATE_CASE", "数据集含重复案例编号或观测窗口。", 422)
    for role in ("reference", "holdout"):
        if has_overlapping_windows([case for case in body.cases if case.role == role]):
            raise AppError("FORECAST_OVERLAPPING_WINDOWS", "同组历史案例的观测窗口不得重叠。", 422)
    for case in body.cases:
        validate_report(case, source.website_url, now)
        if case.period_end - case.period_start != window:
            raise AppError("FORECAST_WINDOW_MISMATCH", "历史案例窗口长度须与指标规则一致。", 422)
    data = body.model_dump(mode="json", include={"rule", "cases"})
    data["source_name"] = source.name
    item = ForecastDataset(name=body.name, source_id=source.id, is_demo=body.is_demo, data=data)
    db.add(item)
    db.flush()
    return dataset_out(item)


def load_cases(dataset: ForecastDataset) -> list[HistoricalCase]:
    return [HistoricalCase.model_validate(item) for item in dataset.data["cases"]]


def run_backtest(db: Session, dataset: ForecastDataset, cutoff: datetime) -> BacktestOut:
    now = utcnow()
    if cutoff > now:
        raise AppError("BACKTEST_FUTURE_CUTOFF", "回测截止时间须在当前时间或之前。", 422)
    rule = ForecastRule.model_validate(dataset.data["rule"])
    cases = load_cases(dataset)
    holdout = sorted((case for case in cases if case.role == "holdout"), key=lambda case: (case.period_start, case.case_id))
    references = [case for case in cases if case.role == "reference"]
    available_holdout = [case for case in holdout if case.available_at <= cutoff]
    if has_overlapping_windows(available_holdout):
        raise AppError("FORECAST_OVERLAPPING_WINDOWS", "留出案例的观测窗口重叠，无法合并评分。", 422)
    rows = []
    for case in available_holdout:
        estimate = reference_frequency(references, rule.threshold, case.period_start)
        outcome = case.value >= rule.threshold
        rows.append(BacktestRow(
            case_id=case.case_id, as_of=case.period_start, outcome_available_at=case.available_at,
            outcome=outcome, estimate=estimate, brier_score=brier_score(estimate.probability, outcome),
        ))
    scores = [row.brier_score for row in rows if row.brier_score is not None]
    average = (sum(scores) / len(scores)).quantize(Decimal("0.000001")) if scores else None
    report = BacktestOut(
        id=uuid4(), dataset_id=dataset.id, model_version=MODEL_VERSION, created_at=now,
        dataset_version=(dataset.data.get("archive") or {}).get("version"),
        cutoff=cutoff, is_demo=dataset.is_demo, rows=rows, scored_count=len(scores), mean_brier_score=average,
        excluded_not_public=len(holdout) - len(available_holdout),
        interpretation="少量留出样本的评分波动较大。" if len(scores) < 30 else "评分以当前留出数据集为限。",
    )
    db.add(ForecastBacktest(id=report.id, dataset_id=dataset.id, created_at=now,
                            data=report.model_dump(mode="json", exclude={"baseline"})))
    db.flush()
    return report
