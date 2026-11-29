from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class IdentityOut(BaseModel):
    kind: str
    trust_level: str
    verification_status: str
    verified_at: datetime | None = None


class FetchAttemptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    started_at: datetime
    finished_at: datetime
    duration_ms: int
    http_status: int | None
    result: Literal["success", "not_modified", "failed", "cooldown"]
    inserted: int
    updated: int
    duplicates: int
    returned: int | None = None
    pages: int | None = None
    error_code: str | None
    failure_reason: str | None
    retry_after: str | None
    etag: str | None
    last_modified: str | None


class FetchRate(BaseModel):
    attempted: int
    successful: int
    success_rate: float | None


class SourceHistoryOut(BaseModel):
    identity: IdentityOut
    days_7: FetchRate
    days_30: FetchRate
    attempts: list[FetchAttemptOut]


class Material(BaseModel):
    title: str
    summary: str
    url: str
    publisher: str | None = None
    publisher_url: str | None = None
    repost_url: str | None = None
    index_source: str | None = None
    source_kind: str
    official_link_status: str
    status: str
    published_at: datetime | None = None
    updated_at: datetime | None = None
    language: str | None = None
    body_excerpt: str | None = None
    raw_hash: str | None = None
    http_status: int | None = None
    verification_reason: str | None = None


class MaterialVersionOut(BaseModel):
    capture_kind: str
    sequence: int
    first_observed_at: datetime
    last_observed_at: datetime
    canonical_url: str | None
    content_hash: str | None
    version_hash: str
    changes: list[str]
    material: Material


class DuplicateOut(BaseModel):
    news_id: UUID
    reason: str
    matching_value: str


class EvidenceCheckOut(BaseModel):
    id: UUID
    status: Literal["located_in_page_excerpt", "unverified"]


class MaterialHistoryOut(BaseModel):
    identity: IdentityOut
    original: Material
    canonical_url: str | None
    first_fetched_at: datetime
    can_capture: bool
    versions: list[MaterialVersionOut]
    duplicates: list[DuplicateOut]
    evidence_checks: list[EvidenceCheckOut]
