from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints

from app.world_schemas import Domain

RelationType = Literal["shared_subject", "precedes", "possible_influence"]
LinkEvidenceIds = Annotated[list[UUID], Field(min_length=1, max_length=12)]
LinkNote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class EventLinkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_event_id: UUID
    relation_type: RelationType
    source_evidence_ids: LinkEvidenceIds
    target_evidence_ids: LinkEvidenceIds
    reasoning: LinkNote
    uncertainties: Annotated[list[LinkNote], Field(min_length=1, max_length=8)]
    shared_entity_id: UUID | None = None
    supporting_impact_id: UUID | None = None
    target_change_id: UUID | None = None


class LinkCitation(BaseModel):
    id: UUID
    position: int
    quote: str
    url: HttpUrl
    kind: str
    verification_status: str


class LinkEndpoint(BaseModel):
    id: UUID
    title: str
    domains: list[Domain]
    published_on: date | None
    evidence: list[LinkCitation]


class EventLinkOut(BaseModel):
    id: UUID
    relation_type: RelationType
    source: LinkEndpoint
    target: LinkEndpoint
    shared_entity_id: UUID | None
    shared_entity_name: str | None
    supporting_impact_id: UUID | None
    target_change_id: UUID | None
    reasoning: str
    uncertainties: list[str]
    verification_status: Literal["metadata_checked", "inference", "test_case"]
    created_at: datetime
    analysis_version: str
