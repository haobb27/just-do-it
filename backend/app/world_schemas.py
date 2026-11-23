from datetime import date
from typing import Literal, get_args
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl, model_validator

Domain = Literal["ai", "macroeconomics", "technology_policy"]
DOMAINS = get_args(Domain)
PILOT_DOMAINS = DOMAINS[1:]


class WorldEventInfo(BaseModel):
    domains: list[Domain] = Field(min_length=1)
    event_type: Literal["legislation", "monetary_policy", "statistical_release", "technology_release"]
    published_on: date
    evidence_standard: str
    source_id: UUID
    reference_url: HttpUrl


class WorldRelationInfo(BaseModel):
    relation_type: Literal["policy_channel", "contextual_association", "operational_dependency"]
    target_domain: Domain
    starts_on: date
    ends_on: date | None = None
    related_event_id: UUID | None = None

    @model_validator(mode="after")
    def check_time_range(self):
        if self.ends_on and self.ends_on < self.starts_on:
            raise ValueError("Impact assessment period ends before it starts")
        return self


class LinkedWorldEvidence(BaseModel):
    event_id: UUID
    title: str
    published_on: date
    url: HttpUrl
    evidence_ids: list[UUID]


class WorldForecastContext(BaseModel):
    domains: list[Domain]
    supporting_impact_ids: list[UUID]
    related_events: list[LinkedWorldEvidence]
