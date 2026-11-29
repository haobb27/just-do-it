from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models import Identity


class SourceIdentity(Base):
    __tablename__ = "source_identities"
    source_id: Mapped[UUID] = mapped_column(ForeignKey("sources.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    trust_level: Mapped[str] = mapped_column(String(30))
    verification_status: Mapped[str] = mapped_column(String(30))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SourceFetchAttempt(Identity, Base):
    __tablename__ = "source_fetch_attempts"
    __table_args__ = (
        CheckConstraint("result IN ('success','not_modified','failed','cooldown')", name="ck_source_fetch_result"),
        Index("ix_source_fetch_source_started", "source_id", "started_at"),
    )
    source_id: Mapped[UUID] = mapped_column(ForeignKey("sources.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int]
    http_status: Mapped[int | None]
    result: Mapped[str] = mapped_column(String(20))
    inserted: Mapped[int]
    updated: Mapped[int]
    duplicates: Mapped[int]
    returned: Mapped[int | None]
    pages: Mapped[int | None]
    error_code: Mapped[str | None] = mapped_column(String(50))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    retry_after: Mapped[str | None] = mapped_column(Text)
    etag: Mapped[str | None] = mapped_column(Text)
    last_modified: Mapped[str | None] = mapped_column(Text)


class NewsMaterialVersion(Identity, Base):
    __tablename__ = "news_material_versions"
    __table_args__ = (
        UniqueConstraint("news_id", "capture_kind", "sequence", name="uq_news_material_sequence"),
        CheckConstraint("capture_kind IN ('feed','page')", name="ck_news_material_kind"),
        Index("ix_news_material_canonical", "canonical_url"),
        Index("ix_news_material_content", "content_hash"),
    )
    news_id: Mapped[UUID] = mapped_column(ForeignKey("news_items.id"))
    capture_kind: Mapped[str] = mapped_column(String(10))
    sequence: Mapped[int]
    first_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    canonical_url: Mapped[str | None] = mapped_column(Text)
    version_hash: Mapped[str] = mapped_column(String(64))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSONB)


class NewsDuplicate(Identity, Base):
    __tablename__ = "news_duplicates"
    __table_args__ = (
        UniqueConstraint("left_id", "right_id", "reason", name="uq_news_duplicate_reason"),
        CheckConstraint("left_id < right_id", name="ck_news_duplicate_order"),
        Index("ix_news_duplicates_right", "right_id"),
    )
    left_id: Mapped[UUID] = mapped_column(ForeignKey("news_items.id"))
    right_id: Mapped[UUID] = mapped_column(ForeignKey("news_items.id"))
    reason: Mapped[str] = mapped_column(String(30))
    matching_value: Mapped[str] = mapped_column(Text)
