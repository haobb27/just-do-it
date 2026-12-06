import re
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StrictBool, field_validator

from app.schemas import ImpactGraphOut, StrictModel


class OccurrenceCondition(StrictModel):
    kind: Literal["occurrence"]
    occurs: StrictBool


class TimingCondition(StrictModel):
    kind: Literal["timing"]
    effective_on: date

    @field_validator("effective_on", mode="before")
    @classmethod
    def iso_date(cls, value):
        if type(value) is date or isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            return value
        raise ValueError("假设日期须为 YYYY-MM-DD")


ScenarioCondition = Annotated[OccurrenceCondition | TimingCondition, Field(discriminator="kind")]
ScenarioName = Annotated[str, Field(min_length=1, max_length=200)]
Revision = Annotated[int, Field(ge=1, strict=True)]
Disposition = Literal["unchanged", "added", "removed", "recalculated", "unresolved"]


class ConditionInput(StrictModel):
    condition_id: UUID | None = None
    change_id: UUID
    condition: ScenarioCondition


class LegacyScenarioCreate(StrictModel):
    name: ScenarioName
    change_id: UUID
    condition: ScenarioCondition


class LegacyScenarioUpdate(StrictModel):
    name: ScenarioName
    condition: ScenarioCondition
    expected_revision: Revision = Field(validation_alias=AliasChoices("expected_revision", "revision"))


class CombinationCreate(StrictModel):
    name: ScenarioName
    conditions: list[ConditionInput] = Field(min_length=1)


class CombinationUpdate(CombinationCreate):
    expected_revision: Revision = Field(validation_alias=AliasChoices("expected_revision", "revision"))


ScenarioCreate = LegacyScenarioCreate | CombinationCreate
ScenarioUpdate = LegacyScenarioUpdate | CombinationUpdate


class ScenarioVersionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    version_id: UUID
    scenario_id: UUID
    revision: int
    scenario_name: str
    branch_status: str
    baseline_fingerprint: str | None
    rules_version: str | None
    snapshot_origin: str
    created_at: datetime


class ScenarioVersionDetail(ScenarioVersionSummary):
    conditions_snapshot: list[dict]
    baseline_snapshot: dict | None
    evidence_snapshot: list | None
    result_snapshot: dict | None


class ScenarioSummary(BaseModel):
    id: UUID
    event_id: UUID
    change_id: UUID | None
    condition_count: int
    name: str
    revision: int
    created_at: datetime
    updated_at: datetime


class ScenarioBaseline(BaseModel):
    review_fingerprints: dict[str, str] | None = Field(default=None, exclude_if=lambda v: v is None)
    graph: ImpactGraphOut
    event_input_hash: str
    event_published_at: datetime | None
    captured_at: datetime


class BaselineCondition(BaseModel):
    kind: Literal["occurrence", "timing"]
    recorded_in_analysis: Literal[True] = True
    effective_on: date | None = None
    evidence_ids: list[UUID]


class ScenarioImpactDifference(BaseModel):
    impact_id: UUID
    disposition: Disposition
    change_ids: list[UUID]
    active_change_ids: list[UUID]
    affected_change_ids: list[UUID] = Field(default_factory=list, exclude_if=lambda value: not value)
    parent_ids: list[UUID]
    removed_parent_ids: list[UUID]
    evidence_ids: list[UUID]
    basis: str
    uncertainties: list[str]


class ScenarioEventLinkDifference(BaseModel):
    link_id: UUID
    disposition: Disposition
    basis: str


class ScenarioDifference(BaseModel):
    event_links: list[ScenarioEventLinkDifference] = Field(default_factory=list, exclude_if=lambda value: not value)
    engine_version: str
    status: Literal["computed", "limited"]
    changes: list[ScenarioImpactDifference]
    counts: dict[Disposition, int]


class SavedCondition(ConditionInput):
    condition_id: UUID
    original_condition: BaselineCondition


class ComparedPath(BaseModel):
    impact_id: UUID
    left: dict | None
    right: dict | None


class ScenarioComparison(BaseModel):
    left_version_id: UUID
    right_version_id: UUID
    same_baseline: bool
    same_rules: bool
    comparable: bool
    left_conditions: list[dict]
    right_conditions: list[dict]
    left_event_links: list[dict]
    right_event_links: list[dict]
    paths: list[ComparedPath]


class ScenarioOut(ScenarioSummary):
    baseline_hash: str
    baseline: ScenarioBaseline
    original_condition: BaselineCondition | None
    condition: ScenarioCondition | None
    conditions: list[SavedCondition]
    result: ScenarioDifference
