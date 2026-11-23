from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints

from app.event_link_schemas import EventLinkCreate, LinkEndpoint

Decision = Literal["accepted", "rejected", "insufficient_evidence"]


class CandidateReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Decision
    reviewer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=800)]
    expected_reviews: Annotated[int, Field(ge=0)]


class ReviewRecord(BaseModel):
    decision: Decision
    reviewer: str
    note: str
    reviewed_at: datetime


class MatchSignal(BaseModel):
    kind: Literal[
        "shared_entity", "related_entity", "topic", "time", "source_reference", "impact_object",
        "recorded_path", "duplicate_source", "direct_impact", "indirect_impact",
    ]
    values: list[str]


class CandidateSnapshot(BaseModel):
    source: LinkEndpoint
    target: LinkEndpoint
    source_url: HttpUrl
    target_url: HttpUrl
    signals: list[MatchSignal]
    days_apart: int | None
    chronology_basis: Literal["occurrence", "publication"] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )
    proposal: EventLinkCreate | None = None


class CandidateOut(CandidateSnapshot):
    id: UUID
    relation_type: Literal["shared_subject", "precedes", "possible_influence", "related_context"]
    status: Literal["pending", "accepted", "rejected", "insufficient_evidence"]
    rule_version: str
    event_link_id: UUID | None
    created_at: datetime
    reviews: list[ReviewRecord]
    source_title_zh: str | None = Field(default=None, exclude_if=lambda value: value is None)
    target_title_zh: str | None = Field(default=None, exclude_if=lambda value: value is None)
