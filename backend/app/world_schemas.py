from datetime import date
from typing import Annotated, Literal, get_args
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl, StringConstraints, model_validator

Domain = Literal[
    "ai", "macroeconomics", "technology_policy", "finance", "international_politics",
    "geopolitics", "policy_regulation", "energy_climate", "culture_society",
]
DOMAINS = get_args(Domain)
PILOT_DOMAINS = ("macroeconomics", "technology_policy")
RegionCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2,3}$")]


class WorldEventInfo(BaseModel):
    domains: list[Domain] = Field(min_length=1)
    event_type: Literal[
        "legislation", "monetary_policy", "statistical_release", "technology_release",
        "market_event", "diplomatic_event", "energy_event", "social_event",
    ]
    published_on: date
    evidence_standard: str
    source_id: UUID
    reference_url: HttpUrl
    occurred_on: date | None = Field(default=None, exclude_if=lambda value: value is None)
    regions: list[RegionCode] = Field(default_factory=list, max_length=30, exclude_if=lambda value: not value)
    keywords: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=30, exclude_if=lambda value: not value,
    )
    importance: int | None = Field(default=None, ge=1, le=5, exclude_if=lambda value: value is None)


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
