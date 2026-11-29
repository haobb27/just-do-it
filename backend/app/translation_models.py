from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class TranslationCache(Base):
    __tablename__ = "translation_cache"
    __table_args__ = (CheckConstraint("status IN ('translated', 'failed')", name="ck_translation_cache_status"),)

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    news_id: Mapped[UUID | None] = mapped_column(ForeignKey("news_items.id", ondelete="CASCADE"), index=True)
    source_hash: Mapped[str] = mapped_column(String(64))
    source_language: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(16))
    method: Mapped[str] = mapped_column(String(120))
    content: Mapped[dict] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class NewsTranslationOut(BaseModel):
    status: Literal["translated", "pending", "failed", "original_zh", "unsupported"]
    title_status: str | None = Field(default=None, exclude_if=lambda value: value is None)
    summary_status: str | None = Field(default=None, exclude_if=lambda value: value is None)
    source_language: str
    source_hash: str
    title_zh: str | None = None
    summary_zh: str | None = None
    method: str | None = None
    updated_at: datetime | None = None


class TextTranslationsOut(BaseModel):
    translated: dict[str, str]
    pending: int
    failed: int
