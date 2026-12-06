"""AIHOT (aihot.news) high-impact AI news adapter."""
from urllib.parse import urlsplit

from app.adapters.sources import (
    JsonSource,
    SourceArticle,
    metadata_text,
    public_article_url,
    source_datetime,
)
from app.errors import AppError

AIHOT_ITEMS_URL = "https://aihot.news/api/v1/items"
AIHOT_HOT_TOPICS_URL = "https://aihot.news/api/v1/hot-topics"
MIN_IMPACT_SCORE = 60


class AIHOTAdapter(JsonSource):
    """Fetch curated, high-impact AI news from AIHOT public JSON API."""

    def fetch(self, feed_url: str) -> list[SourceArticle]:
        if feed_url != AIHOT_ITEMS_URL:
            raise AppError("FEED_URL_FORBIDDEN", "AIHOT 接口地址不在允许列表中。", 502)
        cap = min(25, self.settings.feed_max_items)
        payload = self.request(
            AIHOT_ITEMS_URL,
            {"mode": "selected", "window": "7d", "limit": cap},
            "AIHOT 精选热点",
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            raise AppError("FEED_INVALID", "AIHOT 响应缺少精选资讯列表。", 502)

        # Best-effort hot-topics enrichment to tag multi-source heat rank
        hot_by_id: dict[str, dict] = {}
        try:
            hot_payload = self.request(AIHOT_HOT_TOPICS_URL, None, "AIHOT 热点榜")
            if isinstance(hot_payload, dict) and isinstance(hot_payload.get("items"), list):
                for topic in hot_payload["items"]:
                    if isinstance(topic, dict) and isinstance(topic.get("id"), str):
                        hot_by_id[topic["id"]] = topic
        except AppError:
            pass

        articles: dict[str, SourceArticle] = {}
        for item in payload["items"][:cap]:
            if not isinstance(item, dict):
                continue
            item_id = item.get("id")
            if not isinstance(item_id, str) or not item_id.strip():
                continue
            score = item.get("score")
            hot = hot_by_id.get(item_id)
            if hot is None and isinstance(score, (int, float)) and score < MIN_IMPACT_SCORE:
                continue

            title = metadata_text(item.get("title"), 500)
            summary_raw = metadata_text(item.get("summary"), 500)
            reason = metadata_text(item.get("reason"), 200)
            if not title or not summary_raw:
                continue

            links = item.get("links") if isinstance(item.get("links"), dict) else {}
            orig_url = links.get("original") if isinstance(links.get("original"), str) else ""
            aihot_url = links.get("aihot") if isinstance(links.get("aihot"), str) else ""
            chosen_url = orig_url if public_article_url(orig_url) else aihot_url
            if not chosen_url or not public_article_url(chosen_url):
                continue
            chosen_url = urlsplit(chosen_url)._replace(fragment="").geturl()

            source_info = item.get("source") if isinstance(item.get("source"), dict) else {}
            publisher_name = metadata_text(source_info.get("name"), 120)

            tags = []
            if hot and isinstance(hot.get("rank"), int):
                sc = hot.get("sourceCount")
                tags.append(f"AIHOT 热点 #{hot['rank']}" + (f"（{sc} 个信源讨论）" if isinstance(sc, int) and sc > 1 else ""))
            elif isinstance(score, (int, float)):
                tags.append(f"AIHOT 精选（影响力分 {int(score)}）")
            if publisher_name:
                tags.append(f"出处：{publisher_name}")
            prefix = f"【{' · '.join(tags)}】" if tags else ""
            body = f"{prefix}{summary_raw}"
            if reason and len(body) + len(reason) + 8 <= 600:
                body = f"{body} 关键看点：{reason}"

            orig_title = metadata_text(item.get("originalTitle"), 2000) or title
            published_at = source_datetime(item.get("publishedAt")) or source_datetime(item.get("discoveredAt"))
            category = metadata_text(item.get("category"), 60) or "ai_hot"

            articles.setdefault(
                item_id,
                SourceArticle(
                    external_id=item_id,
                    title=title,
                    summary=body[:600],
                    url=chosen_url,
                    published_at=published_at,
                    official_url=chosen_url if orig_url and chosen_url == urlsplit(orig_url)._replace(fragment="").geturl() else None,
                    source_category=category,
                    original_title=orig_title,
                    original_summary=summary_raw,
                    content_language="zh",
                ),
            )
        return list(articles.values())
