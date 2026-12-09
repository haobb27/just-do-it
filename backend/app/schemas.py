from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from app.event_link_schemas import EventLinkOut
from app.translation_models import NewsTranslationOut
from app.world_schemas import WorldEventInfo, WorldRelationInfo


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class KnowledgeKind(StrEnum):
    FACT = "fact"
    OFFICIAL_STATEMENT = "official_statement"
    MEDIA_REPORT = "media_report"
    INFERENCE = "inference"
    ASSUMPTION = "assumption"


Text = Annotated[str, Field(min_length=1, max_length=2000)]
References = Annotated[list[Annotated[int, Field(ge=0, strict=True)]], Field(max_length=20)]


class EntityInput(StrictModel):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    entity_type: Literal["company", "product", "technology", "person", "organization", "other"]


class Claim(StrictModel):
    description: Text
    kind: KnowledgeKind
    evidence_indices: References


class EvidenceInput(StrictModel):
    quote: Annotated[str, Field(min_length=1, max_length=500)]
    url: HttpUrl
    kind: KnowledgeKind


class ImpactInput(Claim):
    target: Annotated[str, Field(min_length=1, max_length=200)]
    direction: Literal["positive", "negative", "mixed", "unknown"]


class ImpactPath(StrictModel):
    change_indices: References
    parent_indices: References
    reasoning: Text
    uncertainties: Annotated[list[Text], Field(min_length=1, max_length=10)]

    @model_validator(mode="after")
    def valid_path_references(self):
        if not self.change_indices and not self.parent_indices:
            raise ValueError("An impact path requires a change or parent")
        for refs in (self.change_indices, self.parent_indices):
            if len(refs) != len(set(refs)):
                raise ValueError("Duplicate path references")
        return self


ImpactPaths = Annotated[list[ImpactPath], Field(max_length=30)]


class AnalysisOutput(StrictModel):
    summary: Text
    summary_kind: KnowledgeKind
    summary_evidence_indices: References = Field(default_factory=list, exclude_if=lambda values: not values)
    significance: Annotated[list[Claim], Field(max_length=2)] = Field(default_factory=list, exclude_if=lambda values: not values)
    background: Annotated[list[Claim], Field(max_length=5)] = Field(default_factory=list, exclude_if=lambda values: not values)
    cross_domain: Annotated[list[Claim], Field(max_length=5)] = Field(default_factory=list, exclude_if=lambda values: not values)
    verification_questions: Annotated[list[Text], Field(max_length=8)] = Field(default_factory=list, exclude_if=lambda values: not values)
    entities: Annotated[list[EntityInput], Field(max_length=30)]
    changes: Annotated[list[Claim], Field(min_length=1, max_length=30)]
    evidence: Annotated[list[EvidenceInput], Field(min_length=1, max_length=20)]
    impacts: Annotated[list[ImpactInput], Field(max_length=30)]
    uncertainties: Annotated[list[Text], Field(min_length=1, max_length=20)]
    # Structured paths are persisted separately from the original analysis response.
    impact_paths: ImpactPaths | None = Field(default=None, exclude=True)

    @model_validator(mode="after")
    def references_exist(self):
        if any(index >= len(self.evidence) for index in self.summary_evidence_indices):
            raise ValueError("Summary evidence index does not exist")
        for claim in [*self.changes, *self.impacts, *self.background, *self.cross_domain, *self.significance]:
            if any(index >= len(self.evidence) for index in claim.evidence_indices):
                raise ValueError("Evidence index does not exist")
            if (
                claim.kind in (KnowledgeKind.FACT, KnowledgeKind.OFFICIAL_STATEMENT)
                and not claim.evidence_indices
            ):
                raise ValueError("Factual claims require evidence")
        return self


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str


class ErrorEnvelope(BaseModel):
    error: ErrorBody


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    adapter_type: str
    feed_url: str
    website_url: str
    source_kind: str
    usage_notes: str
    license_url: str | None = None
    enabled: bool
    last_fetched_at: datetime | None
    next_fetch_at: datetime | None = None
    last_status: str | None
    last_error: str | None
    last_success_at: datetime | None = None
    last_error_code: str | None = None
    health: Literal["pending", "success", "rate_limited", "network_error", "upstream_error", "unavailable"] = "pending"
    has_cached_news: bool = False
    policy: dict | None = Field(default=None, exclude_if=lambda value: value is None)


class NewsOut(BaseModel):
    analysis_state: str | None = Field(default=None, exclude_if=lambda value: value is None)
    translation: NewsTranslationOut | None = Field(default=None, exclude_if=lambda value: value is None)
    id: UUID
    source_id: UUID
    source_name: str
    source_kind: str
    external_id: str
    canonical_url: str | None = Field(default=None, exclude_if=lambda value: value is None)
    license_url: str | None = Field(default=None, exclude_if=lambda value: value is None)
    title: str
    summary: str
    url: str
    published_at: datetime | None
    official_url: str | None = None
    source_updated_at: datetime | None = None
    source_category: str | None = None
    verification_status: Literal["demo", "official_source", "pending"] = "pending"
    fetched_at: datetime
    domain: str
    is_demo: bool
    event_id: UUID | None
    related_sources: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)


class NewsPage(BaseModel):
    items: list[NewsOut]
    total: int
    limit: int
    offset: int


class IngestionRequest(StrictModel):
    source_ids: Annotated[list[UUID], Field(min_length=1, max_length=10)] | None = None


class IngestionResult(BaseModel):
    source_id: UUID
    source_name: str
    status: Literal["ok", "error", "cached"]
    next_fetch_at: datetime | None = None
    inserted: int
    updated: int = 0
    skipped: int
    returned: int | None = None
    duplicates: int = 0
    pages: int = 0
    error: str | None = None


class IngestionResponse(BaseModel):
    results: list[IngestionResult]
    inserted: int


class EventOut(BaseModel):
    dossier_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    id: UUID
    title: str
    summary: str
    domain: str
    is_demo: bool
    generation_method: str
    model_name: str | None
    provider: str | None
    prompt_version: str
    input_hash: str
    created_at: datetime
    news: NewsOut
    world: WorldEventInfo | None = Field(default=None, exclude_if=lambda value: value is None)
    prior_events: list[dict] = Field(default_factory=list, exclude_if=lambda value: not value)
    background_brief: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    significance_brief: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    verification_questions: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)


class EvidenceOut(EvidenceInput):
    source_kind: str
    verification_status: Literal["unverified", "demo"]


class DossierCitation(BaseModel):
    position: int
    evidence_id: str
    field: str
    news_item_id: UUID
    source_name: str
    source_kind: str
    role: str
    url: HttpUrl
    published_at: datetime | None = None
    material_id: UUID | None = None
    material_version: int | None = None
    material_hash: str | None = None
    independence_group: str
    permission: dict = Field(default_factory=dict)


class AnalysisResponse(BaseModel):
    dossier_id: UUID | None = None
    dossier_citations: list[DossierCitation] = Field(default_factory=list)
    dossier_comparison: dict = Field(default_factory=dict)
    event_id: UUID
    is_demo: bool
    generation_method: str
    provider: str | None
    model_name: str | None
    prompt_version: str
    input_hash: str
    created_at: datetime
    analysis: AnalysisOutput
    evidence: list[EvidenceOut]
    limitations: list[str]


class ImpactChangeOut(BaseModel):
    id: UUID
    description: str
    kind: KnowledgeKind
    evidence_ids: list[UUID]


class ImpactEntityOut(EntityInput):
    id: UUID


class ImpactEvidenceOut(EvidenceOut):
    id: UUID
    position: int


class ImpactRelationOut(BaseModel):
    id: UUID
    target: str
    target_entity_id: UUID | None
    change_ids: list[UUID]
    parent_ids: list[UUID]
    level: Literal["direct", "indirect", "unlinked"]
    description: str
    reasoning: str
    direction: Literal["positive", "negative", "mixed", "unknown"]
    kind: Literal[KnowledgeKind.INFERENCE, KnowledgeKind.ASSUMPTION]
    evidence_ids: list[UUID]
    uncertainties: list[str]
    origin: Literal["structured", "shared_evidence", "unlinked"]
    analysis_version: str
    created_at: datetime
    world: WorldRelationInfo | None = Field(default=None, exclude_if=lambda value: value is None)


class ImpactGraphOut(BaseModel):
    event_id: UUID
    event_title: str
    is_demo: bool
    prompt_version: str
    can_build: bool
    changes: list[ImpactChangeOut]
    entities: list[ImpactEntityOut]
    evidence: list[ImpactEvidenceOut]
    impacts: list[ImpactRelationOut]
    event_links: list[EventLinkOut] = Field(default_factory=list, exclude_if=lambda value: not value)
    world: WorldEventInfo | None = Field(default=None, exclude_if=lambda value: value is None)


class DemoResponse(BaseModel):
    news_id: UUID
    event_id: UUID
    message: str


class LLMStatus(BaseModel):
    configured: bool
    zero_call_limit: bool
    provider: str
    model: str | None


class StatusResponse(BaseModel):
    revision: str | None = Field(default=None, exclude_if=lambda value: value is None)
    phase: str
    domains: list[str]
    llm: LLMStatus
    demo_enabled: bool
    forecast_engine_enabled: bool = False
    scenario_engine_enabled: bool = False


class HealthResponse(BaseModel):
    status: Literal["ok"]
    database: Literal["ok"]
