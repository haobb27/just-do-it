from datetime import datetime
from decimal import Decimal
from itertools import pairwise
from typing import Protocol

from app.forecast_schemas import ForecastEstimate, HistoricalCase

MODEL_VERSION = "binary-reference-frequency-v1"
MIN_REFERENCE_CASES = 5


class ProbabilityEstimator(Protocol):
    def __call__(
        self, cases: list[HistoricalCase], threshold: Decimal, as_of: datetime, *, conditional: bool = False,
    ) -> ForecastEstimate: ...


def has_overlapping_windows(cases: list[HistoricalCase]) -> bool:
    chronological = sorted(cases, key=lambda case: case.period_start)
    return any(left.period_end > right.period_start for left, right in pairwise(chronological))


def reference_frequency(
    cases: list[HistoricalCase], threshold: Decimal, as_of: datetime, *, conditional: bool = False,
) -> ForecastEstimate:
    usable = [] if conditional else sorted(
        (case for case in cases if case.role == "reference" and case.available_at <= as_of),
        key=lambda case: (case.available_at, case.case_id),
    )
    count = len(usable)
    successes = sum(case.value >= threshold for case in usable)
    probability = None
    if conditional:
        reason = "当前参考数据没有针对该假设条件的历史样本。"
    elif has_overlapping_windows(usable):
        reason = "参考案例的观测窗口存在重叠，须核对重复计数后才能估计。"
    elif count < MIN_REFERENCE_CASES:
        reason = f"至少需要 {MIN_REFERENCE_CASES} 条在数据截止时已公开的同口径参考案例。"
    else:
        probability = (Decimal(successes) / count).quantize(Decimal("0.00001"))
        reason = "同口径参考案例的达标次数除以可用案例数。"
    return ForecastEstimate(
        status="estimated" if probability is not None else "insufficient_evidence", probability=probability,
        model_version=MODEL_VERSION, method="empirical_frequency", reason=reason,
        sample_count=count, positive_count=successes, sample_case_ids=[case.case_id for case in usable],
        observed_from=min((case.period_start for case in usable), default=None),
        observed_until=max((case.period_end for case in usable), default=None),
        available_from=usable[0].available_at if usable else None,
        available_until=usable[-1].available_at if usable else None,
    )


def brier_score(probability: Decimal | None, outcome: bool | None) -> Decimal | None:
    if probability is None or outcome is None:
        return None
    return ((probability - Decimal(int(outcome))) ** 2).quantize(Decimal("0.000001"))
