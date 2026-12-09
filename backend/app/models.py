import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    and_,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Identity:
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Source(Identity, Base):
    __tablename__ = "sources"
    name: Mapped[str] = mapped_column(String(200), unique=True)
    adapter_type: Mapped[str] = mapped_column(String(40), default="rss")
    feed_url: Mapped[str] = mapped_column(Text)
    website_url: Mapped[str] = mapped_column(Text)
    source_kind: Mapped[str] = mapped_column(String(40), default="publisher")
    usage_notes: Mapped[str] = mapped_column(Text)
    license_url: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_fetch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rate_limit_streak: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_status: Mapped[str | None] = mapped_column(String(30))
    last_error: Mapped[str | None] = mapped_column(Text)


class NewsItem(Identity, Base):
    __tablename__ = "news_items"
    __table_args__ = (
        UniqueConstraint("source_id", "external_id", name="uq_news_source_external"),
        Index("ix_news_domain_fetched", "domain", "fetched_at"),
        Index("ix_news_demo", "is_demo"),
    )
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id"), index=True)
    external_id: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(500))
    summary: Mapped[str] = mapped_column(String(600))
    url: Mapped[str] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    official_url: Mapped[str | None] = mapped_column(Text)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_category: Mapped[str | None] = mapped_column(String(40))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    domain: Mapped[str] = mapped_column(String(40), default="ai")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[Source] = relationship()
    event: Mapped["Event | None"] = relationship(
        primaryjoin=lambda: and_(NewsItem.id == Event.news_item_id, Event.analysis_dossier_id.is_(None)),
        uselist=False, viewonly=True,
    )


event_entities = Table(
    "event_entities",
    Base.metadata,
    Column("event_id", ForeignKey("events.id", ondelete="CASCADE"), primary_key=True),
    Column("entity_id", ForeignKey("entities.id", ondelete="CASCADE"), primary_key=True),
)


class Entity(Identity, Base):
    __tablename__ = "entities"
    __table_args__ = (UniqueConstraint("name", "entity_type", "domain", name="uq_entity_identity"),)
    name: Mapped[str] = mapped_column(String(200))
    entity_type: Mapped[str] = mapped_column(String(40))
    domain: Mapped[str] = mapped_column(String(40))


class Event(Identity, Base):
    __tablename__ = "events"
    __table_args__ = (
        Index("uq_events_single_news", "news_item_id", unique=True, postgresql_where=text("analysis_dossier_id IS NULL")),
        UniqueConstraint("analysis_dossier_id", "analysis_key", name="uq_events_dossier_analysis"),
        CheckConstraint("(analysis_dossier_id IS NULL) = (analysis_key IS NULL)", name="ck_events_dossier_analysis_pair"),
    )
    news_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("news_items.id"))
    title: Mapped[str] = mapped_column(String(500))
    summary: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(String(40), index=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    generation_method: Mapped[str] = mapped_column(String(40))
    provider: Mapped[str | None] = mapped_column(String(60))
    model_name: Mapped[str | None] = mapped_column(String(200))
    prompt_version: Mapped[str] = mapped_column(String(50))
    input_hash: Mapped[str] = mapped_column(String(64))
    input_snapshot: Mapped[dict] = mapped_column(JSONB)
    analysis_json: Mapped[dict] = mapped_column(JSONB)
    world: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    news: Mapped[NewsItem] = relationship()
    analysis_dossier_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("event_dossiers.id", name="fk_events_analysis_dossier", use_alter=True))
    analysis_key: Mapped[str | None] = mapped_column(String(64))
    entities: Mapped[list[Entity]] = relationship(secondary=event_entities)
    evidence: Mapped[list["Evidence"]] = relationship(order_by="Evidence.position")


class ModelCall(Base):
    __tablename__ = "model_calls"
    __table_args__ = (
        CheckConstraint("status IN ('running', 'succeeded', 'failed', 'interrupted')", name="ck_model_call_status"),
        Index("uq_model_call_running_news", "news_item_id", unique=True, postgresql_where=Column("status") == "running"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    news_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("news_items.id"), index=True)
    request_id: Mapped[str | None] = mapped_column(String(36))
    provider: Mapped[str] = mapped_column(String(60))
    model_name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None]
    stage: Mapped[str] = mapped_column(String(40), default="reserved")
    error_code: Mapped[str | None] = mapped_column(String(80))
    diagnostic: Mapped[dict] = mapped_column(JSONB, default=dict)
    usage: Mapped[dict] = mapped_column(JSONB, default=dict)


class EventChange(Identity, Base):
    __tablename__ = "event_changes"
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    description: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(40))
    evidence_indices: Mapped[list] = mapped_column(JSONB)


class Evidence(Identity, Base):
    __tablename__ = "evidence"
    __table_args__ = (UniqueConstraint("event_id", "position", name="uq_evidence_position"),)
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    news_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("news_items.id"))
    position: Mapped[int]
    quote: Mapped[str] = mapped_column(String(500))
    url: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(40))
    source_kind: Mapped[str] = mapped_column(String(40))
    verification_status: Mapped[str] = mapped_column(String(40), default="unverified")


class ImpactRelation(Identity, Base):
    __tablename__ = "impact_relations"
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    target_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("events.id"))
    target: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    direction: Mapped[str] = mapped_column(String(30))
    kind: Mapped[str] = mapped_column(String(40))
    evidence_indices: Mapped[list] = mapped_column(JSONB)


class ImpactReview(Identity, Base):
    __tablename__ = "impact_reviews"
    __table_args__ = (UniqueConstraint("impact_id", "version", name="uq_impact_review_version"),)
    impact_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("impact_relations.id"))
    version: Mapped[int]
    fingerprint: Mapped[str] = mapped_column(String(64))
    decision: Mapped[str] = mapped_column(String(30))
    reviewer: Mapped[str] = mapped_column(String(120))
    reason: Mapped[str] = mapped_column(Text)
    snapshot: Mapped[dict] = mapped_column(JSONB)


class ImpactDetail(Base):
    __tablename__ = "impact_details"
    impact_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("impact_relations.id", ondelete="CASCADE"), primary_key=True)
    target_entity_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("entities.id"))
    reasoning: Mapped[str] = mapped_column(Text)
    uncertainties: Mapped[list] = mapped_column(JSONB)
    analysis_version: Mapped[str] = mapped_column(String(40))
    origin: Mapped[str] = mapped_column(String(20))
    world: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


impact_change_links = Table(
    "impact_change_links",
    Base.metadata,
    Column("impact_id", ForeignKey("impact_details.impact_id", ondelete="CASCADE"), primary_key=True),
    Column("change_id", ForeignKey("event_changes.id", ondelete="CASCADE"), primary_key=True, index=True),
)


impact_parent_links = Table(
    "impact_parent_links",
    Base.metadata,
    Column("impact_id", ForeignKey("impact_details.impact_id", ondelete="CASCADE"), primary_key=True),
    Column("parent_id", ForeignKey("impact_details.impact_id", ondelete="CASCADE"), primary_key=True, index=True),
    CheckConstraint("impact_id <> parent_id", name="ck_impact_no_self_parent"),
)


class Forecast(Identity, Base):
    __tablename__ = "forecasts"
    __table_args__ = (
        CheckConstraint(
            "probability IS NULL OR (probability >= 0 AND probability <= 1)", name="ck_forecast_probability"
        ),
        CheckConstraint("horizon_end > horizon_start", name="ck_forecast_horizon"),
    )
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id"), index=True)
    impact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("impact_relations.id", name="fk_forecasts_impact_id"))
    scenario_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("scenarios.id", name="fk_forecasts_scenario_id"))
    definition: Mapped[dict | None] = mapped_column(JSONB)
    proposition: Mapped[str] = mapped_column(Text)
    horizon_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    horizon_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    probability: Mapped[Decimal | None] = mapped_column(Numeric(6, 5))
    status: Mapped[str] = mapped_column(String(40), default="draft")


class Scenario(Identity, Base):
    __tablename__ = "scenarios"
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    assumptions: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(40), default="draft")
    baseline_snapshot: Mapped[dict | None] = mapped_column(JSONB)
    baseline_hash: Mapped[str | None] = mapped_column(String(64))
    result: Mapped[dict | None] = mapped_column(JSONB)
    revision: Mapped[int | None]
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ScenarioVariable(Identity, Base):
    __tablename__ = "scenario_variables"
    __table_args__ = (UniqueConstraint("scenario_id", "name", name="uq_scenario_variable"),)
    scenario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("scenarios.id", ondelete="CASCADE"), index=True)
    event_change_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("event_changes.id", name="fk_scenario_variable_change"))
    name: Mapped[str] = mapped_column(String(200))
    original_value: Mapped[dict | list | str | float | int | bool | None] = mapped_column(JSONB)
    modified_value: Mapped[dict | list | str | float | int | bool | None] = mapped_column(JSONB)
    unit: Mapped[str | None] = mapped_column(String(60))


class ScenarioVersion(Base):
    __tablename__ = "scenario_versions"
    __table_args__ = (UniqueConstraint("scenario_id", "revision", name="uq_scenario_version_revision"),)
    version_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    scenario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("scenarios.id"))
    revision: Mapped[int]
    scenario_name: Mapped[str] = mapped_column(String(200))
    branch_status: Mapped[str] = mapped_column(String(40))
    conditions_snapshot: Mapped[list] = mapped_column(JSONB)
    baseline_snapshot: Mapped[dict | None] = mapped_column(JSONB)
    baseline_fingerprint: Mapped[str | None] = mapped_column(String(64))
    result_snapshot: Mapped[dict | None] = mapped_column(JSONB)
    evidence_snapshot: Mapped[list | None] = mapped_column(JSONB)
    rules_version: Mapped[str | None] = mapped_column(Text)
    snapshot_origin: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))


class ForecastOutcome(Identity, Base):
    __tablename__ = "forecast_outcomes"
    forecast_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("forecasts.id"), unique=True)
    outcome: Mapped[str] = mapped_column(String(40))
    resolved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rationale: Mapped[str] = mapped_column(Text)
    evidence_ids: Mapped[list] = mapped_column(JSONB)


class ForecastDataset(Identity, Base):
    __tablename__ = "forecast_datasets"
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id"))
    name: Mapped[str] = mapped_column(String(120))
    is_demo: Mapped[bool]
    data: Mapped[dict] = mapped_column(JSONB)


class ForecastVersion(Identity, Base):
    __tablename__ = "forecast_versions"
    __table_args__ = (UniqueConstraint("forecast_id", "version", name="uq_forecast_version"),)
    forecast_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("forecasts.id"))
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("forecast_datasets.id"))
    version: Mapped[int]
    data: Mapped[dict] = mapped_column(JSONB)


class ForecastReview(Identity, Base):
    __tablename__ = "forecast_reviews"
    __table_args__ = (UniqueConstraint("forecast_id", "sequence", name="uq_forecast_review_sequence"),)
    forecast_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("forecasts.id"))
    sequence: Mapped[int]
    data: Mapped[dict] = mapped_column(JSONB)


class ForecastRetrospective(Identity, Base):
    __tablename__ = "forecast_retrospectives"
    __table_args__ = (
        CheckConstraint(
            "error_category IN ('accurate','timing_mismatch','direction_error',"
            "'assumption_invalidated','external_shock','data_unavailable','overconfident')",
            name="ck_forecast_retrospective_category",
        ),
    )
    forecast_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("forecasts.id"), index=True)
    outcome: Mapped[str] = mapped_column(String(40))
    brier_score: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    error_category: Mapped[str] = mapped_column(String(40))
    reviewer: Mapped[str] = mapped_column(String(120))
    root_cause: Mapped[str] = mapped_column(Text)
    lesson_learned: Mapped[str] = mapped_column(Text)
    evidence_snapshot: Mapped[dict] = mapped_column(JSONB, default=dict)


class ForecastBacktest(Identity, Base):
    __tablename__ = "forecast_backtests"
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("forecast_datasets.id"), index=True)
    data: Mapped[dict] = mapped_column(JSONB)


class PredictionCheck(Identity, Base):
    __tablename__ = "prediction_checks"
    __table_args__ = (
        UniqueConstraint("event_id", "impact_id", name="uq_prediction_checks_event_impact"),
        CheckConstraint("predicted_probability >= 5 AND predicted_probability <= 92", name="ck_pred_check_prob_range"),
        CheckConstraint(
            "status IN ('tracking','verified_hit','verified_partial','verified_miss','inconclusive')",
            name="ck_pred_check_status",
        ),
    )
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    impact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("impact_relations.id", ondelete="CASCADE"))
    event_title: Mapped[str] = mapped_column(String(300))
    target: Mapped[str] = mapped_column(String(160))
    prediction_text: Mapped[str] = mapped_column(Text)
    direction: Mapped[str] = mapped_column(String(20), default="unknown")
    depth_layer: Mapped[int] = mapped_column(Integer, default=1)
    predicted_probability: Mapped[int] = mapped_column(Integer, default=65)
    mapped_tickers: Mapped[list] = mapped_column(JSONB, default=list)
    baseline_prices: Mapped[dict] = mapped_column(JSONB, default=dict)
    latest_prices: Mapped[dict] = mapped_column(JSONB, default=dict)
    check_interval_days: Mapped[int] = mapped_column(Integer, default=3)
    next_check_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    check_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(30), default="tracking")
    verdict_summary: Mapped[str | None] = mapped_column(Text)
    matched_evidence: Mapped[list] = mapped_column(JSONB, default=list)


class PaperPosition(Identity, Base):
    __tablename__ = "paper_positions"
    __table_args__ = (
        CheckConstraint("side IN ('long','short')", name="ck_paper_pos_side"),
        CheckConstraint("status IN ('open','closed')", name="ck_paper_pos_status"),
        CheckConstraint("notional_usd > 0", name="ck_paper_pos_notional"),
    )
    event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("events.id", ondelete="SET NULL"), index=True)
    event_title: Mapped[str] = mapped_column(String(300), default="")
    ticker: Mapped[str] = mapped_column(String(20), index=True)
    name_zh: Mapped[str] = mapped_column(String(80), default="")
    sector: Mapped[str] = mapped_column(String(60), default="全球资产")
    currency: Mapped[str] = mapped_column(String(12), default="USD")
    side: Mapped[str] = mapped_column(String(10), default="long")
    notional_usd: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("10000.00"))
    predicted_probability: Mapped[int] = mapped_column(Integer, default=65)
    target_hold_days: Mapped[int] = mapped_column(Integer, default=3)
    entry_price: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    exit_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    notes: Mapped[str | None] = mapped_column(Text)
