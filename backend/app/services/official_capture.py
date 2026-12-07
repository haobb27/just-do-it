"""Bounded, SSRF-safe first-hand official page capture for news items and event dossiers."""
from __future__ import annotations

from hashlib import sha256
from urllib.parse import urljoin, urlsplit
from uuid import UUID

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.adapters.sources import source_datetime
from app.config import Settings
from app.dossier_models import EventDossier
from app.errors import AppError
from app.models import NewsItem, utcnow
from app.provenance_models import NewsMaterialVersion
from app.provenance_schemas import Material
from app.services.dossier_audit import visible_members
from app.services.page_capture import MAX_PAGE_BYTES, _attribute, _text
from app.services.provenance import canonical_url, material_from_item, observe_material

OFFICIAL_MAX_EXCERPT_CHARS = 2_000

# Curated first-hand official, research, and institutional hosts with safe path prefixes.
OFFICIAL_CAPTURE_HOSTS: dict[str, tuple[str, ...]] = {
    "openai.com": ("/index/", "/blog/", "/research/"),
    "www.openai.com": ("/index/", "/blog/", "/research/"),
    "anthropic.com": ("/news/", "/research/", "/engineering/"),
    "www.anthropic.com": ("/news/", "/research/", "/engineering/"),
    "blog.google": ("/technology/", "/products/", "/outreach-initiatives/", "/innovation-and-ai/"),
    "deepmind.google": ("/discover/blog/", "/technologies/", "/research/"),
    "ai.meta.com": ("/blog/", "/research/"),
    "huggingface.co": ("/blog/",),
    "x.ai": ("/blog/", "/news/"),
    "mistral.ai": ("/news/",),
    "blogs.nvidia.com": ("/blog/",),
    "nvidianews.nvidia.com": ("/news/",),
    "arxiv.org": ("/abs/", "/html/"),
    "github.com": ("/",),
    "www.gov.uk": ("/government/news/",),
    "www.ecb.europa.eu": ("/press/pr/date/",),
    "digital-strategy.ec.europa.eu": ("/en/news/",),
    "www.federalreserve.gov": ("/newsevents/pressreleases/",),
    "www.bis.org": ("/press/", "/publ/"),
    "bis.org": ("/press/", "/publ/"),
}


def can_capture_official_url(value: str | None) -> bool:
    if not value:
        return False
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").lower()
        if (
            parts.scheme != "https"
            or host not in OFFICIAL_CAPTURE_HOSTS
            or parts.port not in (None, 443)
            or parts.username
            or parts.password
            or "%" in parts.path
            or "\\" in parts.path
            or bool(set(parts.path.split("/")) & {".", ".."})
        ):
            return False
        if host == "github.com":
            # Restrict GitHub to release tags or official blog/security pages, never arbitrary user/raw paths
            return "/releases/tag/" in parts.path
        return any(parts.path.startswith(prefix) for prefix in OFFICIAL_CAPTURE_HOSTS[host])
    except ValueError:
        return False


def resolve_official_target(news: NewsItem) -> str | None:
    """Prefer news.official_url (e.g. AIHOT links.original) before news.url if allowlisted."""
    for candidate in (news.official_url, news.url):
        if not candidate:
            continue
        norm = canonical_url(candidate)
        if norm and can_capture_official_url(norm):
            return norm
    return None


def _extract_official_material(data: bytes, snapshot: Material, url: str, code: int) -> Material:
    soup = BeautifulSoup(data, "html.parser")
    for element in soup(["script", "style", "noscript", "iframe", "nav", "footer", "form", "aside"]):
        element.decompose()

    host = (urlsplit(url).hostname or "").lower()
    region = soup.select_one("main article, article, main")
    if host == "github.com":
        region = soup.select_one("main .markdown-body") or region
    elif host == "arxiv.org":
        region = soup.select_one("blockquote.abstract, #abs, main") or region

    paragraphs = []
    if region:
        if host == "www.gov.uk":
            paragraphs = region.select(".govspeak p, .govspeak li, .gem-c-govspeak p")
        elif host == "github.com":
            paragraphs = region.select("li, p")
        if not paragraphs:
            paragraphs = region.select("p, blockquote")

    parts = [txt for p in paragraphs if (txt := _text(p, OFFICIAL_MAX_EXCERPT_CHARS)) and len(txt) >= 12]
    body = "\n".join(parts)[:OFFICIAL_MAX_EXCERPT_CHARS]
    if not body and region:
        body = _text(region, OFFICIAL_MAX_EXCERPT_CHARS)

    published = soup.select_one('meta[property="article:published_time"], meta[itemprop="datePublished"]')
    updated = soup.select_one('meta[property="article:modified_time"], meta[itemprop="dateModified"]')
    heading = _text(soup.select_one("h1"), 2000) or _text(soup.title, 2000)
    excerpt = (f"{heading}\n{body}" if heading and heading not in body else body)[:OFFICIAL_MAX_EXCERPT_CHARS] if body else ""
    summary = _attribute(soup.select_one('meta[name="description"], meta[property="og:description"]'), "content", 8000)

    observed = bool(excerpt and heading)
    return Material(
        title=heading,
        summary=summary,
        url=url,
        publisher=snapshot.publisher or host,
        publisher_url=url,
        repost_url=snapshot.repost_url,
        index_source=snapshot.index_source,
        source_kind="official" if host != "arxiv.org" else "research",
        official_link_status="publisher_page_observed" if observed else "unverified",
        status="page_observed" if observed else "page_unreadable",
        published_at=source_datetime(_attribute(published, "content", 100)),
        updated_at=source_datetime(_attribute(updated, "content", 100)),
        language=_attribute(soup.html, "lang", 35) or None,
        body_excerpt=excerpt or None,
        raw_hash=sha256(data).hexdigest(),
        http_status=code,
        verification_reason="page_content_observed" if observed else "main_content_missing",
    )


def _fetch_official_url(
    target_url: str,
    snapshot: Material,
    timeout: float,
    proxy: str | None = None,
    client: httpx.Client | None = None,
) -> Material:
    url = target_url
    code = None
    reason = "redirect_limit"

    def run_with_client(http: httpx.Client) -> Material | None:
        nonlocal url, code, reason
        for _ in range(4):
            if not can_capture_official_url(url):
                reason = "redirect_outside_allowed_pages"
                break
            with http.stream("GET", url, follow_redirects=False) as response:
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
                    return _extract_official_material(bytes(data), snapshot, url, code)
                reason = "page_too_large"
                break
        return None

    try:
        if client is not None:
            result = run_with_client(client)
            if result is not None:
                return result
        else:
            with httpx.Client(
                timeout=httpx.Timeout(min(timeout, 12.0)),
                trust_env=False,
                proxy=proxy,
                headers={"User-Agent": "FutureLens/2.6 (bounded first-hand official evidence reader)"},
            ) as http:
                result = run_with_client(http)
                if result is not None:
                    return result
    except httpx.TimeoutException:
        reason = "timeout"
    except httpx.HTTPError:
        reason = "network_error"

    status = "page_unavailable" if code in (404, 410) else "page_unverified"
    return Material(
        title="",
        summary="",
        url=target_url,
        source_kind=snapshot.source_kind,
        status=status,
        http_status=code,
        official_link_status="unverified",
        verification_reason=reason,
    )


def capture_news_official(
    db: Session,
    news: NewsItem,
    settings: Settings,
    *,
    force: bool = False,
    client: httpx.Client | None = None,
    commit: bool = True,
) -> dict:
    """Capture first-hand official/research page excerpt along official_url or url into NewsMaterialVersion."""
    if news.is_demo:
        raise AppError("DEMO_CAPTURE_FORBIDDEN", "演示资讯不支持抓取外部官方网页。", 409)

    target_url = resolve_official_target(news)
    if not target_url:
        return {
            "news_id": str(news.id),
            "source": news.source.name if news.source else None,
            "target_url": None,
            "status": "unsupported",
            "captured": False,
            "reason": "url_not_in_official_allowlist",
            "excerpt_length": 0,
        }

    # Check latest observed page capture
    latest_page = db.scalar(
        select(NewsMaterialVersion)
        .where(NewsMaterialVersion.news_id == news.id, NewsMaterialVersion.capture_kind == "page")
        .order_by(NewsMaterialVersion.sequence.desc())
        .limit(1)
    )
    if not force and latest_page is not None:
        mat = (latest_page.payload or {}).get("material") or {}
        if mat.get("status") == "page_observed" and mat.get("body_excerpt"):
            return {
                "news_id": str(news.id),
                "source": news.source.name if news.source else None,
                "target_url": mat.get("url") or target_url,
                "status": "cached",
                "captured": False,
                "version_sequence": latest_page.sequence,
                "excerpt_length": len(mat.get("body_excerpt") or ""),
                "reason": "already_observed",
            }

    db.execute(text("SELECT pg_advisory_xact_lock(710026, hashtext(:news))"), {"news": str(news.id)})
    snapshot = material_from_item(news)
    proxy = str(settings.outbound_proxy) if settings.outbound_proxy else None
    captured = _fetch_official_url(target_url, snapshot, settings.feed_timeout_seconds, proxy=proxy, client=client)
    db.execute(text("SELECT pg_advisory_xact_lock(710025)"))
    version, created = observe_material(db, news, "page", captured, utcnow())
    if commit:
        db.commit()
    return {
        "news_id": str(news.id),
        "source": news.source.name if news.source else None,
        "target_url": captured.url,
        "status": captured.status,
        "captured": captured.status == "page_observed",
        "created_version": created,
        "version_sequence": version.sequence,
        "excerpt_length": len(captured.body_excerpt or ""),
        "http_status": captured.http_status,
        "reason": captured.verification_reason,
    }


def capture_dossier_official_pages(
    db: Session,
    dossier_id: UUID,
    settings: Settings,
    *,
    force: bool = False,
    max_items: int = 8,
    client: httpx.Client | None = None,
) -> dict:
    """Batch-capture first-hand official pages for all eligible articles in an EventDossier."""
    dossier = db.get(EventDossier, dossier_id)
    members = visible_members(db, dossier_id) if dossier else []
    if not dossier or not members:
        raise AppError("DOSSIER_NOT_FOUND", "未找到可用的事件档案。", 404)

    results = []
    counts = {"captured": 0, "cached": 0, "unsupported": 0, "failed": 0}
    for member in members[:max_items]:
        news = db.get(NewsItem, member.news_id)
        if news is None or news.is_demo:
            continue
        res = capture_news_official(db, news, settings, force=force, client=client, commit=True)
        results.append(res)
        if res["captured"]:
            counts["captured"] += 1
        elif res["status"] == "cached":
            counts["cached"] += 1
        elif res["status"] == "unsupported":
            counts["unsupported"] += 1
        else:
            counts["failed"] += 1

    return {
        "dossier_id": str(dossier.id),
        "title": dossier.title,
        "total_members": len(members),
        **counts,
        "results": results,
    }
