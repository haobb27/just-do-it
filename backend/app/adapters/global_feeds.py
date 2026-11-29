"""Public, bounded feeds and index endpoints. No page bodies are requested."""
import hashlib
import re
from urllib.parse import urlsplit

import feedparser

from app.adapters.sources import (
    GOVUK_NEWS_PATH,
    JsonSource,
    RSSAdapter,
    SourceArticle,
    metadata_text,
    rss_time,
    source_datetime,
)
from app.errors import AppError
from app.global_sources import GOVUK_GLOBAL, INDUSTRY_SOURCES, RSS_ENDPOINTS, catalog_article_url
from app.services.provenance import canonical_url


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class GlobalRSS(RSSAdapter):
    accept = "*/*"

    def validate_url(self, url: str):
        # Never follow a redirect to a different feed under the original rights policy.
        if url != self.entry.endpoint:
            raise AppError("FEED_URL_FORBIDDEN", "未登记的全球资讯入口。", 502)

    def fetch(self, feed_url):
        self.entry = RSS_ENDPOINTS.get(feed_url)
        if self.entry is None:
            raise AppError("FEED_URL_FORBIDDEN", "未登记的全球资讯入口。", 502)
        return super().fetch(feed_url)

    def parse(self, data):
        if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
            raise AppError("FEED_UNSAFE_XML", "不支持带实体声明的 XML。", 502)
        parsed = feedparser.parse(data)
        if not parsed.version or (parsed.bozo and not parsed.entries):
            raise AppError("FEED_INVALID", "未收到有效的 RSS 或 Atom。", 502)
        self.returned = len(parsed.entries)
        articles = {}
        for item in parsed.entries[:self.settings.feed_max_items]:
            url = item.get("link", "")
            title = metadata_text(item.get("title"), 2000)
            if not title or not catalog_article_url(self.entry, url):
                continue
            summary = metadata_text(item.get("summary"), 2000) if self.entry.summary else ""
            # arXiv versions are observations of the same work; preserve the actual entry URL.
            key = (canonical_url(url) or url) if self.entry in INDUSTRY_SOURCES else (item.get("id") or url)
            if self.entry.kind == "research":
                key = re.sub(r"v[0-9]+$", "", urlsplit(url).path)
            row = SourceArticle(
                external_id=digest(key), title=title[:500], summary=summary[:600], url=url,
                published_at=rss_time(dict.get(item, "published_parsed")),
                source_updated_at=rss_time(dict.get(item, "updated_parsed")),
                official_url=url if self.entry.kind == "official" else None,
                source_category=self.entry.category, original_title=title, original_summary=summary,
                content_language=parsed.feed.get("language") or "en",
            )
            articles.setdefault(row.external_id, row)
        if parsed.entries and not articles:
            raise AppError("FEED_NO_VALID_ITEMS", "返回条目缺少许可范围内的标题或原文地址。", 502)
        return list(articles.values())


class GovernmentAnnouncements(JsonSource):
    """Use a bounded overlapping window so edits and late-arriving announcements are revisited."""

    def fetch(self, feed_url):
        if feed_url != GOVUK_GLOBAL:
            raise AppError("FEED_URL_FORBIDDEN", "未登记的 GOV.UK 查询入口。", 502)
        cap = min(20, self.settings.feed_max_items)
        count = min(10, cap)
        output = {}
        self.returned = 0
        if cap > count:
            # A validator for page one says nothing about edits to the following page.
            self.validators = {}
        first_headers = None
        for start in range(0, cap, count):
            payload = self.request(feed_url, {
                "filter_content_store_document_type": "press_release", "order": "-public_timestamp",
                "fields": "title,description,link,first_published_at,public_timestamp,content_store_document_type",
                "start": start, "count": min(count, cap - start),
            }, "GOV.UK 公告")
            if first_headers is None:
                first_headers = self.response_headers
            if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
                raise AppError("FEED_INVALID", "GOV.UK 缺少公告列表。", 502)
            items = payload["results"]
            self.returned += len(items)
            for item in items:
                if not isinstance(item, dict):
                    continue
                path = item.get("link")
                if not isinstance(path, str) or not path.startswith("/government/news/"):
                    continue
                if not GOVUK_NEWS_PATH.fullmatch(path):
                    continue
                title = metadata_text(item.get("title"), 2000)
                if not title:
                    continue
                summary = metadata_text(item.get("description"), 2000)
                url = f"https://www.gov.uk{path}"
                output.setdefault(path, SourceArticle(
                    external_id=digest(path), title=title[:500], summary=summary[:600], url=url,
                    published_at=source_datetime(item.get("first_published_at")), official_url=url,
                    source_updated_at=source_datetime(item.get("public_timestamp")),
                    source_category="government_release", original_title=title, original_summary=summary, content_language="en",
                ))
            if len(items) < count:
                break
        self.response_headers = first_headers or {}
        if self.returned and not output:
            raise AppError("FEED_NO_VALID_ITEMS", "GOV.UK 未返回可回查的《政府新闻》条目。", 502)
        return list(output.values())
