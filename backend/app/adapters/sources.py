import calendar
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol
from urllib.parse import urljoin, urlsplit
from uuid import UUID

import feedparser
import httpx
from bs4 import BeautifulSoup

from app.config import Settings
from app.errors import AppError

ALLOWED_FEED_HOSTS = {"openai.com", "www.openai.com", "huggingface.co"}
GOVUK_SEARCH_URL = "https://www.gov.uk/api/search.json"
GOVUK_CATEGORIES = ("press_release", "news_story")
GOVUK_NEWS_PATH = re.compile(r"/government/news/[a-z0-9-]+")
AI_TOPIC = re.compile(r"\b(?:AI|artificial intelligence|machine learning)\b", re.IGNORECASE)


@dataclass(frozen=True)
class SourceArticle:
    external_id: str
    title: str
    summary: str
    url: str
    published_at: datetime | None
    official_url: str | None = None
    source_updated_at: datetime | None = None
    source_category: str | None = None


class SourceAdapter(Protocol):
    def fetch(self, feed_url: str) -> list[SourceArticle]: ...


def plain_text(value: str, limit: int) -> str:
    soup = BeautifulSoup(value, "html.parser")
    for tag in soup(["script", "style", "iframe", "noscript"]):
        tag.decompose()
    return " ".join(soup.get_text(" ", strip=True).split())[:limit]


def public_article_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme in {"http", "https"}
            and bool(parsed.hostname)
            and not parsed.username
            and not parsed.password
        )
    except ValueError:
        return False


def validate_feed_url(url: str) -> None:
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in ALLOWED_FEED_HOSTS
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
    ):
        raise AppError("FEED_URL_FORBIDDEN", "资讯源地址不在服务端允许列表中。", 502)


class RSSAdapter:
    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self.settings = settings
        self.client = client

    def fetch(self, feed_url: str) -> list[SourceArticle]:
        if self.client is not None:
            return self._fetch(self.client, feed_url)
        with httpx.Client(
            timeout=self.settings.feed_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
            proxy=str(self.settings.outbound_proxy) if self.settings.outbound_proxy else None,
        ) as client:
            return self._fetch(client, feed_url)

    def _fetch(self, client: httpx.Client, feed_url: str) -> list[SourceArticle]:
        try:
            for _ in range(4):
                validate_feed_url(feed_url)
                with client.stream(
                    "GET",
                    feed_url,
                    headers={
                        "User-Agent": "FutureLens/0.1 (RSS metadata reader)",
                        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
                    },
                ) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise AppError("FEED_REDIRECT_INVALID", "资讯源返回了无效重定向。", 502)
                        feed_url = urljoin(feed_url, location)
                        continue
                    response.raise_for_status()
                    data = bytearray()
                    for chunk in response.iter_bytes():
                        data.extend(chunk)
                        if len(data) > self.settings.feed_max_bytes:
                            raise AppError("FEED_TOO_LARGE", "资讯源响应超过允许大小。", 502)
                    return self.parse(bytes(data))
            raise AppError("FEED_REDIRECT_LIMIT", "资讯源重定向次数过多。", 502)
        except httpx.TimeoutException as exc:
            stage = {
                httpx.ConnectTimeout: "连接/TLS",
                httpx.ReadTimeout: "读取响应",
                httpx.WriteTimeout: "发送请求",
                httpx.PoolTimeout: "等待连接池",
            }.get(type(exc), "网络请求")
            raise AppError(
                "FEED_TIMEOUT", f"外部资讯源{stage}超时；未自动重试或使用演示数据替代。", 502
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise AppError(
                "FEED_HTTP_ERROR",
                f"外部资讯源返回 HTTP {exc.response.status_code}，未使用演示数据替代。",
                502,
            ) from exc
        except httpx.HTTPError as exc:
            raise AppError("FEED_NETWORK_ERROR", "无法连接外部资讯源，请检查网络或代理。", 502) from exc

    def parse(self, data: bytes) -> list[SourceArticle]:
        upper = data.upper()
        if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
            raise AppError("FEED_UNSAFE_XML", "资讯源 XML 包含不支持的实体声明。", 502)
        parsed = feedparser.parse(data)
        if not parsed.get("version") or (parsed.bozo and not parsed.entries):
            raise AppError("FEED_INVALID", "外部响应不是可解析的 RSS/Atom，未导入资料。", 502)
        articles = []
        for entry in parsed.entries[: self.settings.feed_max_items]:
            title = plain_text(entry.get("title", ""), 500)
            url = entry.get("link", "")
            if not title or not public_article_url(url):
                continue
            timestamp = entry.get("published_parsed") or entry.get("updated_parsed")
            published_at = None
            if timestamp:
                try:
                    published_at = datetime.fromtimestamp(calendar.timegm(timestamp), timezone.utc)
                except (ValueError, OverflowError, OSError):
                    pass
            articles.append(
                SourceArticle(
                    external_id=hashlib.sha256(str(entry.get("id") or url).encode()).hexdigest(),
                    title=title,
                    summary=plain_text(entry.get("summary", ""), 600),
                    url=url,
                    published_at=published_at,
                )
            )
        if parsed.entries and not articles:
            raise AppError("FEED_NO_VALID_ITEMS", "资讯源含条目但缺少有效标题或原文链接。", 502)
        return articles


class GovUKSearchAdapter:
    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self.settings = settings
        self.client = client

    def fetch(self, feed_url: str) -> list[SourceArticle]:
        if feed_url != GOVUK_SEARCH_URL:
            raise AppError("FEED_URL_FORBIDDEN", "资讯源地址不在服务端允许列表中。", 502)
        if self.client is not None:
            return self._fetch(self.client)
        with httpx.Client(
            timeout=self.settings.feed_timeout_seconds,
            trust_env=False,
            proxy=str(self.settings.outbound_proxy) if self.settings.outbound_proxy else None,
        ) as client:
            return self._fetch(client)

    def _fetch(self, client: httpx.Client) -> list[SourceArticle]:
        params = [
            ("q", "artificial intelligence"),
            ("filter_organisations", "department-for-science-innovation-and-technology"),
            *(("filter_content_store_document_type", kind) for kind in GOVUK_CATEGORIES),
            ("fields", "title,description,link,first_published_at,public_timestamp,content_id,content_store_document_type"),
            ("order", "-public_timestamp"),
            ("count", str(min(8, self.settings.feed_max_items))),
        ]
        try:
            with client.stream(
                "GET", GOVUK_SEARCH_URL, params=params, follow_redirects=False,
                headers={"User-Agent": "FutureLens/1.2 (GOV.UK metadata reader)", "Accept": "application/json"},
            ) as response:
                response.raise_for_status()
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > self.settings.feed_max_bytes:
                        raise AppError("FEED_TOO_LARGE", "资讯源响应超过允许大小。", 502)
            payload = json.loads(data)
            if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
                raise ValueError("results must be a list")
        except (ValueError, UnicodeError) as exc:
            raise AppError("FEED_INVALID", "GOV.UK 搜索响应无法解析。", 502) from exc
        except httpx.TimeoutException as exc:
            raise AppError("FEED_TIMEOUT", "GOV.UK 搜索超时。", 502) from exc
        except httpx.HTTPStatusError as exc:
            raise AppError("FEED_HTTP_ERROR", f"GOV.UK 搜索返回 HTTP {exc.response.status_code}。", 502) from exc
        except httpx.HTTPError as exc:
            raise AppError("FEED_NETWORK_ERROR", "无法连接 GOV.UK 搜索。", 502) from exc
        return self._articles(payload["results"][: self.settings.feed_max_items])

    @staticmethod
    def _articles(results: list) -> list[SourceArticle]:
        articles = {}
        for entry in results:
            if not isinstance(entry, dict):
                continue
            path = entry.get("link")
            category = entry.get("content_store_document_type")
            if not isinstance(path, str) or not GOVUK_NEWS_PATH.fullmatch(path) or category not in GOVUK_CATEGORIES:
                continue
            title = metadata_text(entry.get("title"), 500)
            summary = metadata_text(entry.get("description"), 600)
            if not title or not AI_TOPIC.search(f"{title} {summary}"):
                continue
            try:
                content_id = str(UUID(str(entry.get("content_id"))))
            except ValueError:
                continue
            url = f"https://www.gov.uk{path}"
            articles.setdefault(content_id, SourceArticle(
                external_id=content_id,
                title=title,
                summary=summary,
                url=url,
                published_at=source_datetime(entry.get("first_published_at")),
                official_url=url,
                source_updated_at=source_datetime(entry.get("public_timestamp")),
                source_category=category,
            ))
        return list(articles.values())


def metadata_text(value: object, limit: int) -> str:
    return plain_text(value, limit) if isinstance(value, str) else ""


def source_datetime(value: object) -> datetime | None:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is not None:
                return parsed.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    return None


def get_source_adapter(adapter_type: str, settings: Settings) -> SourceAdapter:
    if adapter_type == "rss":
        return RSSAdapter(settings)
    if adapter_type == "govuk_search":
        return GovUKSearchAdapter(settings)
    raise AppError("SOURCE_ADAPTER_UNSUPPORTED", "尚未配置该资讯源的适配器。", 502)
