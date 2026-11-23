from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models import Identity


class EventLinkCandidate(Identity, Base):
    __tablename__ = "event_link_candidates"
    __table_args__ = (
        UniqueConstraint("pair_key", "relation_type", name="uq_candidate_pair_kind"),
        CheckConstraint("source_event_id <> target_event_id", name="ck_candidate_distinct_events"),
        CheckConstraint("status IN ('pending','accepted','rejected','insufficient_evidence')", name="ck_candidate_status"),
        CheckConstraint("(status = 'accepted') = (event_link_id IS NOT NULL)", name="ck_candidate_accepted_link"),
    )

    pair_key: Mapped[str] = mapped_column(String(73))
    source_event_id: Mapped[UUID] = mapped_column(ForeignKey("events.id"), index=True)
    target_event_id: Mapped[UUID] = mapped_column(ForeignKey("events.id"), index=True)
    event_link_id: Mapped[UUID | None] = mapped_column(ForeignKey("event_links.id"))
    relation_type: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24))
    rule_version: Mapped[str] = mapped_column(String(40))
    snapshot: Mapped[dict] = mapped_column(JSONB)
    reviews: Mapped[list] = mapped_column(JSONB, default=list)
