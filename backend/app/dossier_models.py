"""Reviewable article matches and event dossiers independent of M1–M4 snapshots."""
from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models import Identity


class NewsMatch(Identity, Base):
    __tablename__ = "news_matches"
    __table_args__ = (
        UniqueConstraint("left_id", "right_id", name="uq_news_matches_pair"),
        CheckConstraint("left_id < right_id", name="ck_news_matches_pair_order"),
        CheckConstraint("status IN ('pending','confirmed','rejected')", name="ck_news_matches_status"),
        CheckConstraint(
            "relation IN ('same_event','reprint','related_event','shared_fact')", name="ck_news_matches_relation",
        ),
    )
    left_id: Mapped[UUID] = mapped_column(ForeignKey("news_items.id"), index=True)
    right_id: Mapped[UUID] = mapped_column(ForeignKey("news_items.id"), index=True)
    relation: Mapped[str] = mapped_column(String(24))
    score: Mapped[int]
    signals: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    review_note: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dossier_id: Mapped[UUID | None] = mapped_column(ForeignKey("event_dossiers.id"))


class EventDossier(Identity, Base):
    __tablename__ = "event_dossiers"

    existing_event_id: Mapped[UUID | None] = mapped_column(ForeignKey("events.id"), unique=True)
    anchor_news_id: Mapped[UUID] = mapped_column(ForeignKey("news_items.id"))
    title: Mapped[str] = mapped_column(Text)
    summary_zh: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(40))
    entities: Mapped[list] = mapped_column(JSONB)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DossierArticle(Base):
    __tablename__ = "dossier_articles"
    dossier_id: Mapped[UUID] = mapped_column(ForeignKey("event_dossiers.id"), primary_key=True)
    news_id: Mapped[UUID] = mapped_column(ForeignKey("news_items.id"), primary_key=True, index=True)
    candidate_id: Mapped[UUID | None] = mapped_column(ForeignKey("news_matches.id"))
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    role: Mapped[str] = mapped_column(String(24))
    origin: Mapped[str | None] = mapped_column(Text)
    snapshot: Mapped[dict] = mapped_column(JSONB)
