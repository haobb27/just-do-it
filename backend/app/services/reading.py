"""Select a bounded passage from a saved publisher observation for reading and analysis."""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import NewsItem
from app.provenance_models import NewsMaterialVersion


def page_passage(db: Session, news: NewsItem) -> dict:
    version = db.scalar(select(NewsMaterialVersion).where(
        NewsMaterialVersion.news_id == news.id, NewsMaterialVersion.capture_kind == "page",
        NewsMaterialVersion.payload["material"]["status"].as_string() == "page_observed",
        NewsMaterialVersion.payload["material"]["url"].as_string() == news.url,
        NewsMaterialVersion.payload["material"]["official_link_status"].as_string() == "publisher_page_observed",
    ).order_by(NewsMaterialVersion.sequence.desc()).limit(1))
    if not version:
        return {}
    material = version.payload["material"]
    # Prefer complete publisher sentences over navigation text and cut-off paragraphs.
    body = material.get("body_excerpt") or ""
    sentences = re.findall(r"[^.!?。！？\n]+[.!?。！？](?=\s|$|[\u3400-\u9fff])", body)
    selected = []
    for sentence in sentences:
        sentence = sentence.strip()
        if 30 <= len(sentence) <= 420 and sentence not in selected and sentence != news.title:
            if sum(map(len, selected)) + len(sentence) > 650:
                break
            if selected and (selected[-1] + "\n" + sentence) not in body:
                break
            selected.append(sentence)
            if len(selected) == 2:
                break
    if not selected:
        return {}
    return {"page_excerpt": "\n".join(selected), "page_version": version.sequence,
            "page_hash": version.version_hash, "page_observed_at": version.first_observed_at.isoformat()}


def has_material(summary: str, excerpt: str = "") -> bool:
    # A title alone (or a fragment with only a few words) cannot ground an impact analysis.
    text = (summary + " " + excerpt).strip()
    return len(text.split()) >= 6 or len(re.findall(r"[\u3400-\u9fff]", text)) >= 12
