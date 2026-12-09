import calendar
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Protocol
from urllib.parse import urljoin, urlsplit
from uuid import UUID

import feedparser
import httpx
from bs4 import BeautifulSoup

from app.config import Settings
from app.errors import AppError
from app.release_catalog import GOOGLE_GENAI, TRANSFORMERS

ALLOWED_FEED_HOSTS = {
    "openai.com",
    "www.openai.com",
    "huggingface.co",
    "blog.google",
    "deepmind.google",
    "blogs.nvidia.com",
    "aws.amazon.com",
    "techcrunch.com",
    "www.theverge.com",
    "the-decoder.com",
    "www.technologyreview.com",
    "www.marktechpost.com",
    "bair.berkeley.edu",
    "www.qbitai.com",
    # Global Macroeconomics, Finance, Geopolitics, Energy & Chips
    "search.cnbc.com",
    "www.ft.com",
    "www.bis.org",
    "feeds.bbci.co.uk",
    "news.un.org",
    "www.theguardian.com",
    "www.aljazeera.com",
    "www.carbonbrief.org",
    "www.canarymedia.com",
    "semiengineering.com",
    "www.eetimes.com",
    "oilprice.com",
    "sspai.com",
}
GOVUK_SEARCH_URL = "https://www.gov.uk/api/search.json"
GDELT_DOC_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
HUGGING_FACE_BLOG_URL = "https://huggingface.co/blog/feed.xml"
RELEASE_FEEDS = {project.api: project for project in (GOOGLE_GENAI, TRANSFORMERS)}
STABLE_TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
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
    original_title: str | None = None
    original_summary: str | None = None
    original_digest: str | None = None
    content_language: str | None = None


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


class FeedNotModified(Exception):
    pass


class FeedTransport:
    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self.settings = settings
        self.client = client
        self.validators: dict[str, str] = {}
        self.http_status: int | None = None
        self.pages = 0
        self.returned: int | None = None
        self.response_headers: dict[str, str] = {}

    def check_response(self, response: httpx.Response, name: str):
        self.http_status = response.status_code
        self.pages += 1
        self.response_headers = {
            key: value[:2048] for key in ("etag", "last-modified", "retry-after")
            if (value := response.headers.get(key)) and value.isascii()
            and all(32 <= ord(char) < 127 for char in value)
        }
        if response.status_code == 304:
            raise FeedNotModified
        if response.status_code == 429:
            raise FeedRateLimited(name, self.response_headers.get("retry-after"))
        response.raise_for_status()


def rss_time(timestamp) -> datetime | None:
    if timestamp:
        try:
            return datetime.fromtimestamp(calendar.timegm(timestamp), timezone.utc)
        except (ValueError, OverflowError, OSError):
            pass
    return None


class RSSAdapter(FeedTransport):
    validate_url = staticmethod(validate_feed_url)
    accept = "application/rss+xml, application/atom+xml, application/xml, text/xml"

    def fetch(self, feed_url: str) -> list[SourceArticle]:
        if self.client is not None:
            return self._fetch(self.client, feed_url)
        budget = self.settings.feed_timeout_seconds
        timeout = httpx.Timeout(budget, connect=min(budget, 5)) if feed_url == HUGGING_FACE_BLOG_URL else budget
        with httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
            proxy=str(self.settings.outbound_proxy) if self.settings.outbound_proxy else None,
        ) as client:
            return self._fetch(client, feed_url)

    def _fetch(self, client: httpx.Client, feed_url: str) -> list[SourceArticle]:
        try:
            for hop in range(4):
                self.validate_url(feed_url)
                with client.stream(
                    "GET",
                    feed_url,
                    headers={
                        "User-Agent": "FutureLens/0.1 (RSS metadata reader)",
                        "Accept": self.accept,
                        **(self.validators if hop == 0 else {}),
                    },
                ) as response:
                    if response.is_redirect and response.status_code != 304:
                        location = response.headers.get("location")
                        if not location:
                            raise AppError("FEED_REDIRECT_INVALID", "资讯源返回了无效重定向。", 502)
                        feed_url = urljoin(feed_url, location)
                        continue
                    self.check_response(response, "RSS")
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
        self.returned = len(parsed.entries)
        articles = []
        for entry in parsed.entries[: self.settings.feed_max_items]:
            title = plain_text(entry.get("title", ""), 500)
            url = entry.get("link", "")
            if not title or not public_article_url(url):
                continue
            original_summary = entry.get("summary") or entry.get("description") or ""
            if not original_summary:
                contents = entry.get("content")
                if isinstance(contents, list) and contents and isinstance(contents[0], dict):
                    original_summary = contents[0].get("value") or ""
            articles.append(
                SourceArticle(
                    external_id=hashlib.sha256(str(entry.get("id") or url).encode()).hexdigest(),
                    title=title,
                    summary=plain_text(original_summary, 600),
                    url=url,
                    published_at=rss_time(dict.get(entry, "published_parsed")),
                    source_updated_at=rss_time(dict.get(entry, "updated_parsed")),
                    original_title=plain_text(entry.get("title", ""), 2000),
                    original_summary=plain_text(original_summary, 8000),
                    original_digest=hashlib.sha256(original_summary.encode()).hexdigest() if original_summary else None,
                    content_language=parsed.feed.get("language"),
                )
            )
        if parsed.entries and not articles:
            raise AppError("FEED_NO_VALID_ITEMS", "资讯源含条目但缺少有效标题或原文链接。", 502)
        return articles


class FeedRateLimited(AppError):
    def __init__(self, service_name: str, retry_after: str | None):
        super().__init__("FEED_RATE_LIMITED", f"{service_name} 返回限流响应。", 502)
        self.retry_at = parse_retry_after(retry_after, datetime.now(timezone.utc))


def parse_retry_after(header: str | None, now: datetime) -> datetime | None:
    if not header:
        return None
    value = header.strip()
    if value.isascii() and value.isdecimal():
        try:
            return now + timedelta(seconds=int(value))
        except (ValueError, OverflowError):
            return datetime.max.replace(tzinfo=timezone.utc)
    try:
        date = parsedate_to_datetime(value)
        return date.astimezone(timezone.utc) if date.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


class JsonSource(FeedTransport):
    def request(self, url: str, params, service_name: str, accept: str = "application/json"):
        if self.client is not None:
            return self._request(self.client, url, params, service_name, accept)
        with httpx.Client(
            timeout=self.settings.feed_timeout_seconds,
            trust_env=False,
            proxy=str(self.settings.outbound_proxy) if self.settings.outbound_proxy else None,
        ) as client:
            return self._request(client, url, params, service_name, accept)

    def _request(self, client: httpx.Client, url: str, params, service_name: str, accept: str):
        try:
            with client.stream(
                "GET", url, params=params, follow_redirects=False,
                headers={"User-Agent": "FutureLens/1.3 (public metadata reader)", "Accept": accept, **self.validators},
            ) as response:
                self.check_response(response, service_name)
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > self.settings.feed_max_bytes:
                        raise AppError("FEED_TOO_LARGE", "资讯源响应超过允许大小。", 502)
                return json.loads(data)
        except ValueError as exc:
            raise AppError("FEED_INVALID", f"{service_name} 返回了无法解析的 JSON。", 502) from exc
        except httpx.TimeoutException as exc:
            stage = "连接/TLS" if isinstance(exc, httpx.ConnectTimeout) else "读取" if isinstance(exc, httpx.ReadTimeout) else "请求"
            raise AppError("FEED_TIMEOUT", f"{service_name} {stage}超时。", 502) from exc
        except httpx.HTTPStatusError as exc:
            raise AppError("FEED_HTTP_ERROR", f"{service_name} 返回 HTTP {exc.response.status_code}。", 502) from exc
        except httpx.HTTPError as exc:
            raise AppError("FEED_NETWORK_ERROR", f"无法连接 {service_name}。", 502) from exc


class GitHubReleaseAdapter(JsonSource):
    def fetch(self, feed_url: str) -> list[SourceArticle]:
        project = RELEASE_FEEDS.get(feed_url)
        if project is None:
            raise AppError("FEED_URL_FORBIDDEN", "发布仓库不在允许列表中。", 502)
        cap = min(10, self.settings.feed_max_items)
        rows = self.request(feed_url, {"per_page": cap}, project.label, "application/vnd.github+json")
        if not isinstance(rows, list):
            raise AppError("FEED_INVALID", "GitHub 发布响应缺少发布列表。", 502)
        articles = {}
        for row in rows[:cap]:
            if not isinstance(row, dict) or row.get("draft") is not False or row.get("prerelease") is not False:
                continue
            tag, identifier = row.get("tag_name"), row.get("id")
            if (
                not isinstance(tag, str) or len(tag) > 64 or not STABLE_TAG.fullmatch(tag)
                or type(identifier) is not int or identifier <= 0
            ):
                continue
            url = f"{project.page}/tag/{tag}"
            published_at = source_datetime(row.get("published_at"))
            if row.get("html_url") != url or published_at is None:
                continue
            body = row.get("body")
            articles.setdefault(tag, SourceArticle(
                external_id=tag, title=f"{project.label} {tag}",
                summary=f"官方发布档案记录了稳定版 {tag}。具体变更见原始发布页。",
                url=url, published_at=published_at, official_url=url, source_category="software_release",
                source_updated_at=source_datetime(row.get("updated_at")),
                original_title=metadata_text(row.get("name"), 2000) or None,
                original_summary=metadata_text(body, 8000) or None,
                original_digest=hashlib.sha256(body.encode()).hexdigest() if isinstance(body, str) and body else None,
            ))
        return list(articles.values())


class GdeltDocAdapter(JsonSource):
    def fetch(self, feed_url: str) -> list[SourceArticle]:
        if feed_url != GDELT_DOC_URL:
            raise AppError("FEED_URL_FORBIDDEN", "GDELT 地址不在允许列表中。", 502)
        cap = min(5, self.settings.feed_max_items)
        payload = self.request(feed_url, {
            "query": '"artificial intelligence"', "mode": "ArtList", "format": "json",
            "maxrecords": cap, "timespan": "3d", "sort": "DateDesc",
        }, "GDELT DOC")
        if not isinstance(payload, dict) or not isinstance(payload.get("articles"), list):
            raise AppError("FEED_INVALID", "GDELT DOC 响应缺少报道列表。", 502)
        articles = {}
        for item in payload["articles"][:cap]:
            if not isinstance(item, dict):
                continue
            title = metadata_text(item.get("title"), 500)
            url = item.get("url")
            if not title or not isinstance(url, str) or not public_article_url(url):
                continue
            url = urlsplit(url)._replace(fragment="").geturl()
            external_id = hashlib.sha256(url.encode()).hexdigest()
            articles.setdefault(external_id, SourceArticle(external_id, title, "", url, None))
        return list(articles.values())


class GovUKSearchAdapter(FeedTransport):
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
                headers={"User-Agent": "FutureLens/1.2 (GOV.UK metadata reader)", "Accept": "application/json", **self.validators},
            ) as response:
                self.check_response(response, "GOV.UK 搜索")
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
                original_title=metadata_text(entry.get("title"), 2000) or None,
                original_summary=metadata_text(entry.get("description"), 8000) or None,
                content_language="en",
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
    if adapter_type in {"global_rss", "govuk_global"}:
        from app.adapters.global_feeds import GlobalRSS, GovernmentAnnouncements

        return GlobalRSS(settings) if adapter_type == "global_rss" else GovernmentAnnouncements(settings)
    if adapter_type == "rss":
        return RSSAdapter(settings)
    if adapter_type == "govuk_search":
        return GovUKSearchAdapter(settings)
    if adapter_type == "github_releases":
        return GitHubReleaseAdapter(settings)
    if adapter_type == "gdelt_doc":
        return GdeltDocAdapter(settings)
    if adapter_type == "aihot":
        from app.adapters.aihot import AIHOTAdapter

        return AIHOTAdapter(settings)
    raise AppError("SOURCE_ADAPTER_UNSUPPORTED", "尚未配置该资讯源的适配器。", 502)
