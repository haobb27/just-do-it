"""Curate high-signal sources: ensure AIHOT selected feed is enabled, disable noisy/broken feeds."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.aihot import AIHOT_ITEMS_URL
from app.models import Source

AIHOT_SOURCE_NAME = "AIHOT · 全球 AI 精选热点"
NOISY_SOURCE_NAMES = (
    "Eurostat · 统计目录更新",
    "GDELT DOC（可选）",
    "Google Gen AI Python SDK",
    "Hugging Face Transformers",
)


def curate_sources(db: Session) -> dict:
    created = False
    aihot = db.scalar(select(Source).where(Source.adapter_type == "aihot"))
    if aihot is None:
        aihot = Source(
            name=AIHOT_SOURCE_NAME,
            adapter_type="aihot",
            feed_url=AIHOT_ITEMS_URL,
            website_url="https://aihot.news",
            source_kind="aggregator",
            enabled=True,
            license_url="https://aihot.news/api/v1/items",
            usage_notes="AIHOT 精选高影响力 AI 热点雷达（含热度评分、多信源讨论数与原始出处链接）。"
                        "用作高信号事件发现入口；正式 M2 审核与 M4 预测仍须回溯原始一手来源核验。",
        )
        db.add(aihot)
        created = True
    else:
        aihot.enabled = True
        aihot.feed_url = AIHOT_ITEMS_URL

    disabled = []
    for src in db.scalars(select(Source).where(Source.name.in_(NOISY_SOURCE_NAMES))):
        if src.enabled:
            src.enabled = False
            disabled.append(src.name)

    db.flush()
    return {"aihot_id": str(aihot.id), "aihot_created": created, "disabled": disabled}
