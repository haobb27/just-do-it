import httpx
import pytest

from app.adapters.global_feeds import GlobalRSS, GovernmentAnnouncements
from app.errors import AppError
from app.global_sources import GLOBAL_SOURCES, catalog_source
from app.models import NewsItem, Source
from app.services.ingestion import ingest_source
from app.services.translations import news_tasks, news_translations
from app.translate import record_attempt

ARXIV = GLOBAL_SOURCES[-1]
GOV = GLOBAL_SOURCES[0]
FED = GLOBAL_SOURCES[1]
ATOM = """<feed xmlns="http://www.w3.org/2005/Atom"><title>arXiv</title>
<entry><id>http://arxiv.org/abs/2601.00001v1</id><title>Research title</title>
<link type="text/html" rel="alternate" href="http://arxiv.org/abs/2601.00001v1"/>
<published>2026-01-02T09:00:00Z</published><updated>2026-01-03T09:00:00Z</updated>
<summary>Permission is not assumed for this abstract.</summary></entry></feed>"""


def transport(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_arxiv_preserves_time_url_and_title_and_never_persists_abstract(settings):
    with transport(lambda req: httpx.Response(200, text=ATOM, headers={"ETag": '"a"'})) as client:
        adapter = GlobalRSS(settings, client)
        article, = adapter.fetch(ARXIV.endpoint)
        assert article.url == "http://arxiv.org/abs/2601.00001v1"
        assert article.published_at.hour == 9 and article.source_updated_at.day == 3
        assert article.original_summary == "" and article.summary == "" and not article.official_url
        assert adapter.returned == adapter.pages == 1
        assert adapter.response_headers["etag"] == '"a"'


def test_unknown_redirect_is_not_followed(settings):
    calls = []

    def handler(req):
        calls.append(req.url.host)
        return httpx.Response(302, headers={"Location": "https://invalid.example/publish"})

    with transport(handler) as client:
        with pytest.raises(AppError, match="未登记"):
            GlobalRSS(settings, client).fetch(FED.endpoint)
    assert calls == ["www.federalreserve.gov"]


def test_government_pages_are_bounded_and_overlap_by_original_path(settings):
    starts = []

    def handler(req):
        start = int(req.url.params["start"])
        starts.append(start)
        assert "if-none-match" not in req.headers
        rows = [{"title": "Policy release", "link": f"/government/news/notice{i}",
                 "public_timestamp": "2026-02-01T00:00:00Z"} for i in range(start, start + 10)]
        if start:
            rows[0]["link"] = "/government/news/notice0"
        return httpx.Response(200, json={"results": rows}, headers={"ETag": f'"page{start}"'})

    with transport(handler) as client:
        adapter = GovernmentAnnouncements(settings.model_copy(update={"feed_max_items": 20}), client)
        adapter.validators = {"If-None-Match": '"a"'}
        rows = adapter.fetch(GOV.endpoint)
    assert starts == [0, 10] and adapter.returned == 20 and adapter.pages == 2 and len(rows) == 19
    assert rows[0].published_at is None and rows[0].source_updated_at is not None
    assert adapter.response_headers["etag"] == '"page0"'


def test_global_ingestion_isolation_backoff_and_idempotency(settings, db_session, monkeypatch):
    import app.services.ingestion as module
    fed, arxiv = Source(**FED.definition()), Source(**ARXIV.definition())
    db_session.add_all([fed, arxiv])
    db_session.commit()

    def factory(kind, config):
        return GlobalRSS(config, transport(lambda req: httpx.Response(429, headers={"Retry-After": "3600"})
            if req.url.host == "www.federalreserve.gov" else httpx.Response(200, text=ATOM)))

    monkeypatch.setattr(module, "get_source_adapter", factory)
    failed = ingest_source(db_session, fed, settings)
    added = ingest_source(db_session, arxiv, settings)
    assert failed.status == "error" and fed.rate_limit_streak == 1
    assert failed.next_fetch_at > fed.last_fetched_at
    assert added.inserted == 1
    assert ingest_source(db_session, arxiv, settings).status == "cached"
    arxiv.next_fetch_at = arxiv.last_fetched_at
    db_session.commit()
    assert ingest_source(db_session, arxiv, settings).duplicates == 1


def test_global_translation_fields_cache_independently(db_session, news):
    src = Source(**GOV.definition())
    db_session.add(src)
    db_session.flush()
    news.source = src
    news.title, news.summary = "Research update", "Original text"
    db_session.flush()
    title, summary = news_tasks(news)
    assert title.key != summary.key
    record_attempt(db_session, title, "unit", "translated", {"title_zh": "研究更新"})
    record_attempt(db_session, summary, "unit", "failed", {"error": "test"})
    db_session.flush()
    value = news_translations(db_session, [news])[news.id]
    assert (value.title_zh, value.summary_zh, value.summary_status) == ("研究更新", None, "failed")
    news.summary = "Revision of the original text"
    assert news_tasks(news)[0].key == title.key


def test_source_catalog_denies_kind_and_endpoint_changes():
    values = FED.definition()
    source = Source(**values)
    assert catalog_source(source) == FED
    source.feed_url = GOV.endpoint
    assert catalog_source(source) is None


def test_list_scope_and_kind_filter(client, db_session, news):
    source = Source(**ARXIV.definition())
    db_session.add(source)
    db_session.flush()
    global_news = NewsItem(source_id=source.id, external_id="macro-01", title="Test headline",
                           summary="", url="https://arxiv.org/abs/2601.00001", domain="macroeconomics")
    db_session.add(global_news)
    db_session.flush()
    q = client.get("/api/v1/news?scope=all&source_kind=research&order=published")
    assert q.status_code == 200
    assert [x["id"] for x in q.json()["items"]] == [str(global_news.id)]
    assert client.get("/api/v1/news?source_kind=research").json()["total"] == 0
