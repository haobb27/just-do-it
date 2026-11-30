from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StrictBool

from app.schemas import ImpactGraphOut, StrictModel


class OccurrenceCondition(StrictModel):
    kind: Literal["occurrence"]
    occurs: StrictBool


class TimingCondition(StrictModel):
    kind: Literal["timing"]
    effective_on: date


ScenarioCondition = Annotated[OccurrenceCondition | TimingCondition, Field(discriminator="kind")]
ScenarioName = Annotated[str, Field(min_length=1, max_length=200)]
Revision = Annotated[int, Field(ge=1, strict=True)]
Disposition = Literal["unchanged", "added", "removed", "recalculated", "unresolved"]


class ScenarioCreate(StrictModel):
    name: ScenarioName
    change_id: UUID
    condition: ScenarioCondition


class ScenarioUpdate(StrictModel):
    name: ScenarioName
    condition: ScenarioCondition
    expected_revision: Revision = Field(validation_alias=AliasChoices("expected_revision", "revision"))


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
    change_id: UUID
    name: str
    revision: int
    created_at: datetime
    updated_at: datetime


class ScenarioBaseline(BaseModel):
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


class ScenarioOut(ScenarioSummary):
    baseline_hash: str
    baseline: ScenarioBaseline
    original_condition: BaselineCondition
    condition: ScenarioCondition
    result: ScenarioDifference
