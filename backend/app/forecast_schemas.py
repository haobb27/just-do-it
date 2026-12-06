from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, HttpUrl, computed_field, model_validator

from app.event_link_schemas import EventLinkOut
from app.schemas import StrictModel
from app.world_schemas import WorldForecastContext

Label = Annotated[str, Field(min_length=1, max_length=120)]
Note = Annotated[str, Field(min_length=1, max_length=1000)]
Measurement = Annotated[Decimal, Field(max_digits=12, decimal_places=4, allow_inf_nan=False)]
WindowDays = Annotated[int, Field(ge=1, le=366, strict=True)]
ReviewState = Literal["occurred", "not_occurred", "uncertain", "undeterminable"]


class ForecastRule(StrictModel):
    metric: Label
    unit: Annotated[str, Field(min_length=1, max_length=30)]
    threshold: Measurement
    window_days: WindowDays


class OfficialReport(StrictModel):
    report_url: HttpUrl
    excerpt: Note
    period_start: AwareDatetime
    period_end: AwareDatetime
    available_at: AwareDatetime
    value: Measurement

    @model_validator(mode="after")
    def check_timeline(self):
        if not self.period_start < self.period_end <= self.available_at:
            raise ValueError("Require period_start < period_end <= available_at")
        return self


class HistoricalCase(OfficialReport):
    case_id: Label
    role: Literal["reference", "holdout"]


class DatasetCreate(StrictModel):
    name: Label
    source_id: UUID
    is_demo: bool
    rule: ForecastRule
    cases: Annotated[list[HistoricalCase], Field(min_length=1, max_length=300)]


class ArchiveRelease(StrictModel):
    id: Annotated[int, Field(gt=0, strict=True)]
    tag_name: str
    published_at: AwareDatetime
    html_url: HttpUrl
    url: HttpUrl


class ArchiveProvenance(BaseModel):
    version: str
    protocol: str
    publisher_url: HttpUrl
    source_url: HttpUrl
    collected_at: AwareDatetime
    release_count: int
    reference_count: int
    holdout_count: int
    availability_rule: str


class DatasetSummary(BaseModel):
    id: UUID
    name: str
    source_id: UUID
    source_name: str
    is_demo: bool
    rule: ForecastRule
    created_at: AwareDatetime
    archive: ArchiveProvenance | None = None


class DatasetOut(DatasetSummary):
    cases: list[HistoricalCase]
    archive_releases: list[ArchiveRelease] = Field(default_factory=list)


class ForecastCreate(StrictModel):
    intent: Literal["draft", "pending_review", "publish"] = "publish"
    event_link_ids: list[UUID] = Field(default_factory=list, max_length=12)
    impact_id: UUID
    scenario_id: UUID | None = None
    scenario_revision: int | None = Field(default=None, ge=1, strict=True)
    source_id: UUID
    rule: ForecastRule
    dataset_id: UUID | None = None


    @model_validator(mode="after")
    def revision_requires_branch(self):
        if self.scenario_revision is not None and self.scenario_id is None:
            raise ValueError("指定假设修订时必须选择分支")
        return self


class ForecastVersionCreate(StrictModel):
    expected_version: Annotated[int, Field(ge=1, strict=True)]
    dataset_id: UUID | None = None
    note: Note


class OutcomeReviewCreate(StrictModel):
    expected_review: Annotated[int, Field(ge=0, strict=True)]
    reviewer: Label
    rationale: Note
    reports: Annotated[list[OfficialReport], Field(max_length=12)]
    replace_previous: bool = False
    unavailable: bool = False


class ForecastEstimate(BaseModel):
    status: Literal["estimated", "insufficient_evidence"]
    probability: Decimal | None
    method: str
    model_version: str
    reason: str
    sample_count: int
    positive_count: int
    sample_case_ids: list[str]
    observed_from: AwareDatetime | None = None
    observed_until: AwareDatetime | None = None
    available_from: AwareDatetime | None = None
    available_until: AwareDatetime | None = None


class ForecastDefinition(BaseModel):
    admission: dict | None = None
    requested_dataset_id: UUID | None = None
    event_id: UUID
    impact_id: UUID
    source_id: UUID
    source_name: str
    source_website: HttpUrl
    is_demo: bool
    rule: ForecastRule
    question: str
    horizon_start: AwareDatetime
    deadline: AwareDatetime
    evidence_ids: list[UUID]
    scenario: dict | None = None
    event_links: list[EventLinkOut] = Field(default_factory=list, exclude_if=lambda value: not value)
    world: WorldForecastContext | None = Field(default=None, exclude_if=lambda value: value is None)


class ForecastVersionOut(BaseModel):
    version: int
    created_at: AwareDatetime
    data_cutoff: AwareDatetime
    dataset_id: UUID | None
    definition: ForecastDefinition
    estimate: ForecastEstimate
    note: str
    state_at_publication: Literal["open", "simulation"]
    brier_score: Decimal | None = None

    @computed_field
    @property
    def is_pre_window(self) -> bool:
        return self.data_cutoff <= self.created_at < self.definition.horizon_start


class ForecastSummary(BaseModel):
    id: UUID
    definition: ForecastDefinition
    probability: Decimal | None
    status: Literal["draft", "pending_review", "simulation", "open", "awaiting_review", "resolved", "undeterminable"]


class ForecastReviewOut(BaseModel):
    id: UUID
    sequence: int
    reviewed_at: AwareDatetime
    reviewer: str
    rationale: str
    outcome: ReviewState
    reports: list[OfficialReport]
    replaced_previous: bool


class ForecastOut(ForecastSummary):
    revisions_open: bool
    versions: list[ForecastVersionOut]
    reviews: list[ForecastReviewOut]


class BacktestCreate(StrictModel):
    cutoff: AwareDatetime


class BacktestRow(BaseModel):
    case_id: str
    as_of: AwareDatetime
    outcome_available_at: AwareDatetime
    outcome: bool
    estimate: ForecastEstimate
    brier_score: Decimal | None


class BacktestBaseline(BaseModel):
    method: Literal["fixed_50_percent"] = "fixed_50_percent"
    probability: Decimal
    scored_count: int
    mean_brier_score: Decimal | None


class BacktestOut(BaseModel):
    id: UUID
    dataset_id: UUID
    dataset_version: str | None = None
    model_version: str
    cutoff: AwareDatetime
    created_at: AwareDatetime
    is_demo: bool
    rows: list[BacktestRow]
    scored_count: int
    mean_brier_score: Decimal | None
    excluded_not_public: int
    interpretation: str

    @computed_field
    @property
    def baseline(self) -> BacktestBaseline:
        # With p=0.50 either binary outcome gives a squared error of 0.25.
        count = sum(row.brier_score is not None for row in self.rows)
        return BacktestBaseline(
            probability=Decimal("0.50"), scored_count=count,
            mean_brier_score=Decimal("0.250000") if count else None,
        )
