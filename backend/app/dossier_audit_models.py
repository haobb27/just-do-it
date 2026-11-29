"""Phase D audit and membership overlay. No legacy evidence is rewritten."""
from uuid import UUID

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models import Identity


class DossierAction(Identity, Base):
    __tablename__ = "dossier_actions"
    __table_args__ = (
        CheckConstraint("kind IN ('merge','review','split','undo','brief')", name="ck_dossier_action_kind"),
        Index("ix_dossier_actions_dossier_time", "dossier_id", "created_at"),
        Index("ix_dossier_actions_other_time", "other_dossier_id", "created_at"),
    )
    dossier_id: Mapped[UUID | None] = mapped_column(ForeignKey("event_dossiers.id"))
    other_dossier_id: Mapped[UUID | None] = mapped_column(ForeignKey("event_dossiers.id"))
    candidate_id: Mapped[UUID | None] = mapped_column(ForeignKey("news_matches.id"))
    reverses_id: Mapped[UUID | None] = mapped_column(ForeignKey("dossier_actions.id"), unique=True)
    kind: Mapped[str] = mapped_column(String(12))
    note: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB)


class DossierVisibility(Base):
    __tablename__ = "dossier_visibility"
    __table_args__ = (
        ForeignKeyConstraint(["dossier_id", "news_id"], ["dossier_articles.dossier_id", "dossier_articles.news_id"]),
    )
    dossier_id: Mapped[UUID] = mapped_column(primary_key=True)
    news_id: Mapped[UUID] = mapped_column(primary_key=True)
    active: Mapped[bool] = mapped_column(Boolean)
