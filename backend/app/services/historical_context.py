"""Historical context recall for deep causal analysis, plus near-duplicate news clustering."""
import re
from datetime import timedelta
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import Event, NewsItem

STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "over", "about", "after",
    "new", "how", "why", "what", "when", "will", "are", "was", "has", "have", "been", "more",
    "news", "blog", "post", "update", "report", "says", "announces", "introducing", "release",
    "人工智能", "发布", "推出", "宣布", "最新", "模型", "公司", "技术", "系统", "行业", "分析",
}
ASCII_TOKEN = re.compile(r"[a-z0-9][a-z0-9._-]{2,}", re.I)
CJK_CHUNK = re.compile(r"[\u4e00-\u9fff]{2,}")


def extract_terms(*texts: str) -> set[str]:
    terms: set[str] = set()
    for text in texts:
        if not text:
            continue
        for match in ASCII_TOKEN.findall(text.lower()):
            cleaned = match.strip("._-")
            if len(cleaned) >= 3 and cleaned not in STOPWORDS:
                terms.add(cleaned)
        for chunk in CJK_CHUNK.findall(text):
            if len(chunk) <= 4:
                if chunk not in STOPWORDS:
                    terms.add(chunk)
            else:
                # 2-gram and 3-gram slices for Chinese entity/topic overlap
                for n in (2, 3):
                    for idx in range(0, min(len(chunk) - n + 1, 24)):
                        gram = chunk[idx : idx + n]
                        if gram not in STOPWORDS:
                            terms.add(gram)
    return terms


def recall_prior_events(db: Session, news: NewsItem, limit: int = 5) -> list[dict]:
    """Recall up to `limit` strictly prior real events sharing entities or topic terms."""
    if news.is_demo:
        return []
    query_terms = extract_terms(news.title, news.summary)
    if not query_terms:
        return []

    cutoff = news.published_at or news.fetched_at
    candidates = list(
        db.scalars(
            select(Event)
            .options(joinedload(Event.entities), joinedload(Event.news))
            .where(Event.is_demo.is_(False), Event.news_item_id != news.id)
            .order_by(Event.created_at.desc())
            .limit(80)
        ).unique()
    )

    scored: list[tuple[float, Event, list[str]]] = []
    for ev in candidates:
        ev_time = (ev.news.published_at if ev.news else None) or ev.created_at
        if cutoff and ev_time and ev_time > cutoff:
            continue
        entity_names = [e.name for e in ev.entities]
        ev_entity_terms = extract_terms(*entity_names)
        ev_text_terms = extract_terms(ev.title, ev.summary)
        entity_hits = query_terms & ev_entity_terms
        text_hits = query_terms & ev_text_terms
        score = len(entity_hits) * 3.0 + len(text_hits - entity_hits) * 1.0
        if score >= 3.0 or (len(entity_hits) >= 1 and len(text_hits) >= 1):
            matched = sorted(entity_hits) + sorted(text_hits - entity_hits)
            scored.append((score, ev, matched[:5]))

    scored.sort(key=lambda item: (-item[0], item[1].created_at), reverse=False)
    # Sort descending by score, then newest event first
    scored.sort(key=lambda item: (item[0], item[1].created_at), reverse=True)

    result = []
    for _, ev, matched in scored[:limit]:
        ev_date = (ev.news.published_at if ev.news and ev.news.published_at else ev.created_at)
        result.append({
            "event_id": str(ev.id),
            "date": ev_date.strftime("%Y-%m-%d") if ev_date else None,
            "title": ev.title,
            "summary": ev.summary[:240],
            "entities": [e.name for e in ev.entities][:6],
            "matched_terms": matched,
        })
    return result


def _norm_url(url: str) -> str:
    try:
        parts = urlsplit(url.strip().lower())
        host = parts.netloc.removeprefix("www.")
        path = parts.path.rstrip("/")
        return f"{host}{path}"
    except Exception:
        return url.strip().lower()


def _item_rank(item: NewsItem) -> tuple[int, int, int]:
    has_event = 1 if item.event is not None else 0
    is_zh = 1 if any("\u4e00" <= ch <= "\u9fff" for ch in (item.title or "")) else 0
    summary_len = len(item.summary or "")
    return (has_event, is_zh, summary_len)


def dedup_news_cluster(items: list[NewsItem]) -> list[tuple[NewsItem, list[str]]]:
    """Group duplicate/same-topic news items within 7 days, returning (representative, merged_source_names)."""
    clusters: list[dict] = []
    for item in items:
        norm = _norm_url(item.official_url or item.url)
        terms = extract_terms(item.title)
        ts = item.published_at or item.fetched_at

        matched_cluster = None
        for cluster in clusters:
            c_ts = cluster["ts"]
            if ts and c_ts and abs(ts - c_ts) > timedelta(days=7):
                continue
            if norm and norm in cluster["urls"]:
                matched_cluster = cluster
                break
            c_terms = cluster["terms"]
            if terms and c_terms:
                inter = len(terms & c_terms)
                denom = min(len(terms), len(c_terms))
                if inter >= 2 and denom > 0 and (inter / denom) >= 0.5:
                    matched_cluster = cluster
                    break

        if matched_cluster is None:
            clusters.append({
                "rep": item,
                "urls": {norm} if norm else set(),
                "terms": set(terms),
                "ts": ts,
                "sources": [item.source.name],
            })
        else:
            if norm:
                matched_cluster["urls"].add(norm)
            matched_cluster["terms"].update(terms)
            if item.source.name not in matched_cluster["sources"]:
                matched_cluster["sources"].append(item.source.name)
            if _item_rank(item) > _item_rank(matched_cluster["rep"]):
                matched_cluster["rep"] = item

    return [
        (c["rep"], [name for name in c["sources"] if name != c["rep"].source.name])
        for c in clusters
    ]
