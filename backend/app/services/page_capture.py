from hashlib import sha256
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from app.adapters.sources import source_datetime
from app.provenance_schemas import Material

MAX_PAGE_BYTES = 1_500_000
MAX_EXCERPT_CHARS = 1_000
PAGES = {
    "openai.com": ("/index/",),
    "www.openai.com": ("/index/",),
    "huggingface.co": ("/blog/",),
    "www.gov.uk": ("/government/news/",),
    "github.com": ("/googleapis/python-genai/releases/tag/", "/huggingface/transformers/releases/tag/"),
    "www.ecb.europa.eu": ("/press/pr/date/",),
    "digital-strategy.ec.europa.eu": ("/en/news/",),
}


def can_capture_url(value: str) -> bool:
    try:
        parts = urlsplit(value)
        return (
            parts.scheme == "https" and parts.hostname in PAGES and parts.port in (None, 443)
            and not parts.username and not parts.password and not parts.query
            and "%" not in parts.path and "\\" not in parts.path and not set(parts.path.split("/")) & {".", ".."}
            and any(parts.path.startswith(prefix) for prefix in PAGES[parts.hostname])
        )
    except ValueError:
        return False


def publisher_host(value: str) -> str | None:
    host = urlsplit(value).hostname
    return "openai.com" if host == "www.openai.com" else host


def _text(element, limit):
    return " ".join(element.get_text(" ", strip=True).split())[:limit] if element else ""


def _attribute(element, field, limit):
    return (element.get(field) or "").strip()[:limit] if element else ""


def page_metadata(data: bytes, snapshot: Material, url: str, code: int) -> Material:
    soup = BeautifulSoup(data, "html.parser")
    for element in soup(["script", "style", "noscript", "iframe", "nav", "footer", "form"]):
        element.decompose()
    region = soup.select_one("main article, main, article")
    if urlsplit(url).hostname == "github.com":
        region = soup.select_one("main .markdown-body")
    paragraphs = region.select(".govspeak p, .govspeak li, .gem-c-govspeak p") if region else []
    if region and urlsplit(url).hostname == "github.com":
        paragraphs = region.select("li, p")
    if not paragraphs and region:
        paragraphs = region.select("p")
    body = "\n".join(_text(p, MAX_EXCERPT_CHARS) for p in paragraphs)[:MAX_EXCERPT_CHARS]
    if not body:
        body = _text(region, MAX_EXCERPT_CHARS)
    published = soup.select_one('meta[property="article:published_time"], meta[itemprop="datePublished"]')
    updated = soup.select_one('meta[property="article:modified_time"], meta[itemprop="dateModified"]')
    heading = _text(soup.select_one("h1"), 2000) or _text(soup.title, 2000)
    excerpt = (f"{heading}\n{body}" if heading and heading not in body else body)[:MAX_EXCERPT_CHARS] if body else ""
    summary = _attribute(soup.select_one('meta[name="description"], meta[property="og:description"]'), "content", 8000)
    # A successful fetch proves what was observed at capture time, even for official sites.
    same_publisher = snapshot.publisher_url and publisher_host(snapshot.publisher_url) == publisher_host(url)
    return Material(
        title=heading, summary=summary, url=url, publisher=snapshot.publisher if same_publisher else None,
        publisher_url=url if same_publisher else None, repost_url=snapshot.repost_url, index_source=snapshot.index_source,
        source_kind=snapshot.source_kind,
        official_link_status="publisher_page_observed" if same_publisher and snapshot.source_kind == "official"
        and excerpt and heading else "unverified",
        status="page_observed" if excerpt and heading else "page_unreadable",
        published_at=source_datetime(_attribute(published, "content", 100)),
        updated_at=source_datetime(_attribute(updated, "content", 100)),
        language=_attribute(soup.html, "lang", 35) or None, body_excerpt=excerpt or None,
        raw_hash=sha256(data).hexdigest(), http_status=code,
        verification_reason="page_content_observed" if excerpt and heading else "main_content_missing",
    )


def capture_page(snapshot: Material, timeout: int, proxy: str | None = None):
    url = snapshot.url
    code = None
    reason = "redirect_limit"
    try:
        with httpx.Client(timeout=httpx.Timeout(min(timeout, 12)), trust_env=False, proxy=proxy,
                          headers={"User-Agent": "FutureLens/2.4 (bounded public evidence reader)"}) as client:
            for _ in range(4):
                if not can_capture_url(url) or publisher_host(url) != publisher_host(snapshot.url):
                    reason = "redirect_outside_allowed_pages"
                    break
                with client.stream("GET", url, follow_redirects=False) as response:
                    code = response.status_code
                    if response.is_redirect:
                        url = urljoin(url, response.headers.get("location", ""))
                        continue
                    if code != 200:
                        reason = "http_error"
                        break
                    if "text/html" not in response.headers.get("content-type", "").lower():
                        reason = "unsupported_content_type"
                        break
                    data = bytearray()
                    for chunk in response.iter_bytes():
                        data.extend(chunk)
                        if len(data) > MAX_PAGE_BYTES:
                            break
                    if len(data) <= MAX_PAGE_BYTES:
                        return page_metadata(bytes(data), snapshot, url, code)
                    reason = "page_too_large"
                    break
    except httpx.TimeoutException:
        reason = "timeout"
    except httpx.HTTPError:
        reason = "network_error"

    status = "page_unavailable" if code in (404, 410) else "page_unverified"
    return Material(title="", summary="", url=snapshot.url, source_kind=snapshot.source_kind,
                    status=status, http_status=code, official_link_status="unverified",
                    verification_reason=reason)
