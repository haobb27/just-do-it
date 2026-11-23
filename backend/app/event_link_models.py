from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models import Identity, utcnow


class EventLink(Identity, Base):
    __tablename__ = "event_links"
    __table_args__ = (
        UniqueConstraint("source_event_id", "target_event_id", "relation_type", name="uq_event_link_pair_kind"),
        CheckConstraint("source_event_id <> target_event_id", name="ck_event_link_distinct_endpoints"),
        CheckConstraint(
            "(relation_type = 'shared_subject' AND source_event_id < target_event_id AND shared_entity_id IS NOT NULL "
            "AND supporting_impact_id IS NULL AND target_change_id IS NULL) OR "
            "(relation_type = 'precedes' AND shared_entity_id IS NULL AND supporting_impact_id IS NULL AND target_change_id IS NULL) OR "
            "(relation_type = 'possible_influence' AND shared_entity_id IS NULL AND supporting_impact_id IS NOT NULL)",
            name="ck_event_link_kind_fields",
        ),
    )

    source_event_id: Mapped[UUID] = mapped_column(ForeignKey("events.id"))
    target_event_id: Mapped[UUID] = mapped_column(ForeignKey("events.id"), index=True)
    relation_type: Mapped[str] = mapped_column(String(32))
    source_evidence_ids: Mapped[list] = mapped_column(JSONB)
    target_evidence_ids: Mapped[list] = mapped_column(JSONB)
    shared_entity_id: Mapped[UUID | None] = mapped_column(ForeignKey("entities.id"))
    supporting_impact_id: Mapped[UUID | None] = mapped_column(ForeignKey("impact_details.impact_id"))
    target_change_id: Mapped[UUID | None] = mapped_column(ForeignKey("event_changes.id"))
    reasoning: Mapped[str] = mapped_column(Text)
    uncertainties: Mapped[list] = mapped_column(JSONB)
    analysis_version: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
