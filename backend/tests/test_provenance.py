from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from test_event_candidates import check

from app.adapters.sources import HUGGING_FACE_BLOG_URL, RSSAdapter
from app.models import NewsItem, Source
from app.services.analysis import source_snapshot
from app.world_pilot import import_pilot


def register(db, name, *, feed="https://openai.com/news/rss.xml", kind="official", homepage="https://openai.com"):
    source = Source(name=name, adapter_type="rss", feed_url=feed, website_url=homepage,
                    source_kind=kind, usage_notes="Explicit synthetic Phase B fixture")
    db.add(source)
    db.flush()
    return source


def rss(doc):
    return f'<rss version="2.0"><channel><title>Test feed</title>{doc}</channel></rss>'


def item(id_, title, summary, url):
    return f"<item><guid>{id_}</guid><title>{title}</title><description>{summary}</description><link>{url}</link></item>"


def test_fetch_audit_http_cache_and_source_isolation(client, db_session, settings, monkeypatch):
    source = register(db_session, "Phase B official")
    other = register(db_session, "Phase B publisher", feed=HUGGING_FACE_BLOG_URL, kind="publisher",
                     homepage="https://huggingface.co")
    calls = []
    status = [(200, {"ETag": '"session-a"', "Last-Modified": "Mon, 06 Nov 2023 10:00:00 GMT"}),
              (304, {}), (503, {"Retry-After": "600"}), (429, {"Retry-After": "1200"}), ("timeout", {})]

    def transport(request):
        calls.append(request)
        if request.url.host == "huggingface.co":
            return httpx.Response(200, text=rss(""))
        code, headers = status.pop(0)
        if code == "timeout":
            raise httpx.ReadTimeout("test-only", request=request)
        return httpx.Response(code, headers=headers, text=rss(item("1", "Original", "Quoted sentence", "https://openai.com/index/fixture")))

    with httpx.Client(transport=httpx.MockTransport(transport)) as http:
        monkeypatch.setattr("app.services.ingestion.get_source_adapter", lambda *args: RSSAdapter(settings, http))
        for _ in range(3):
            check(client.post("/api/v1/ingestions", json={"source_ids": [str(source.id), str(other.id)]}))
        cached = check(client.post("/api/v1/ingestions", json={"source_ids": [str(source.id)]}))
        assert cached["results"][0]["status"] == "cached"
        for _ in range(2):
            source.next_fetch_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db_session.commit()
            check(client.post("/api/v1/ingestions", json={"source_ids": [str(source.id)]}))

    history = check(client.get(f"/api/v1/sources/{source.id}/fetch-history"))
    rows = history["attempts"]
    assert [row["result"] for row in rows] == ["failed", "failed", "cooldown", "failed", "not_modified", "success"]
    assert [row["http_status"] for row in rows] == [None, 429, None, 503, 304, 200]
    assert [row["error_code"] for row in rows] == ["FEED_TIMEOUT", "FEED_RATE_LIMITED", None, "FEED_HTTP_ERROR", None, None]
    assert rows[1]["retry_after"] == "1200" and rows[3]["retry_after"] == "600"
    assert rows[-1]["etag"] == '"session-a"' and rows[-1]["last_modified"]
    second = [request for request in calls if request.url.host == "openai.com"][1]
    assert second.headers["if-none-match"] == '"session-a"' and "if-modified-since" in second.headers
    assert history["days_7"] == history["days_30"] == {"attempted": 5, "successful": 2, "success_rate": 0.4}
    assert history["identity"]["trust_level"] == "documented_channel"
    assert check(client.get(f"/api/v1/sources/{other.id}/fetch-history"))["days_7"]["successful"] == 3


def test_feed_versions_and_duplicate_edges_preserve_originals(client, db_session, settings, monkeypatch):
    sources = [register(db_session, name) for name in ("A", "B", "C")]
    urls = ["https://openai.com/index/fixture?utm_source=one", "https://openai.com/index/fixture",
            "https://openai.com/index/another"]
    responses = iter([
        item("1", "First title", "Same body", urls[0]),
        item("1", "Alternate title", "Same body", urls[1]),
        item("1", "New headline", "Same body", urls[2]),
        item("1", "Updated title", "Updated body", urls[0]),
        item("1", "Updated title", "Updated body", urls[0]),
        item("1", "First title", "Same body", urls[0]),
    ])
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=rss(next(responses))))) as http:
        monkeypatch.setattr("app.services.ingestion.get_source_adapter", lambda *args: RSSAdapter(settings, http))
        for source in sources:
            result = check(client.post("/api/v1/ingestions", json={"source_ids": [str(source.id)]}))
            assert result["inserted"] == 1
        for expected in (1, 0, 1):
            result = check(client.post("/api/v1/ingestions", json={"source_ids": [str(sources[0].id)]}))
            assert result["results"][0]["updated"] == expected and result["inserted"] == 0
    items = [db_session.scalar(select(NewsItem).where(NewsItem.source_id == source.id)) for source in sources]
    detail = check(client.get(f"/api/v1/news/{items[0].id}/provenance"))
    assert items[0].title == "First title" and items[0].summary == "Same body" and items[0].url == urls[0]
    assert detail["original"]["status"] == "legacy_unverified"
    assert detail["canonical_url"] == urls[1]
    assert {row["reason"] for row in detail["duplicates"]} == {"same_original_url", "possible_same_content"}
    versions = detail["versions"]
    assert [row["sequence"] for row in versions] == [3, 2, 1]
    assert versions[0]["version_hash"] == versions[2]["version_hash"]
    assert versions[1]["last_observed_at"] >= versions[1]["first_observed_at"]
    assert {"title", "summary"}.issubset(versions[1]["changes"])
    assert versions[1]["material"]["title"] == "Updated title"


def test_page_capture_links_existing_evidence_without_mutating_event(client, db_session, monkeypatch):
    event, _ = import_pilot(db_session)
    news = event.news
    endpoint = f"/api/v1/news/{news.id}/provenance"
    analysis = f"/api/v1/events/{event.id}/analysis"
    before = check(client.get(analysis))
    initial = check(client.get(endpoint))
    assert initial["versions"] == [] and initial["can_capture"]
    assert all(row["status"] == "unverified" for row in initial["evidence_checks"])
    assert initial["original"]["official_link_status"] == "declared"
    payload = """<html lang="en"><head><title>Official title</title>
        <meta property="article:published_time" content="2023-09-21T09:00:00Z">
        </head><body><main><article><h1>Official headline</h1>
        <p>stimulate the European design ecosystem</p></article></main></body></html>"""
    responses = iter([(200, payload), (200, payload), (410, "")])
    @contextmanager
    def stream(self, method, url, **kwargs):
        assert method == "GET" and url == news.url
        code, body = next(responses)
        yield httpx.Response(code, text=body, headers={"Content-Type": "text/html"}, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx.Client, "stream", stream)
    captured = check(client.post(endpoint + "/capture"))
    first, = captured["versions"]
    assert first["material"]["status"] == "page_observed"
    assert first["material"]["official_link_status"] == "publisher_page_observed"
    assert first["first_observed_at"] > first["material"]["published_at"]
    assert any(row["status"] == "located_in_page_excerpt" for row in captured["evidence_checks"])
    assert check(client.post(endpoint + "/capture"))["versions"][0]["sequence"] == 1
    history = check(client.post(endpoint + "/capture"))
    assert [row["material"]["status"] for row in history["versions"]] == ["page_unavailable", "page_observed"]
    assert history["versions"][1]["material"] == first["material"]
    assert check(client.get(analysis)) == before


def test_index_and_offsite_article_do_not_inherit_official_status(db_session):
    source = register(db_session, "Official site")
    offsite = NewsItem(source=source, title="External", summary="Synthetic", url="https://example.invalid/a", is_demo=False)
    assert source_snapshot(offsite)["source_kind"] == "publisher"
    source.adapter_type = "gdelt_doc"
    assert source_snapshot(offsite)["source_kind"] == "index"
