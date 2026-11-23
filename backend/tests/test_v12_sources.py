from datetime import datetime, timezone
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import func, select

from app.adapters.sources import GOVUK_SEARCH_URL, GovUKSearchAdapter, RSSAdapter, SourceArticle
from app.errors import AppError
from app.models import Event, Source
from app.seed import seed_sources
from app.services import ingestion


def make_item(**overrides):
    return {
        "content_id": str(uuid4()),
        "title": "[测试数据] AI research plan",
        "description": "<p>Metadata only</p><script>ignored</script>",
        "link": "/government/news/test-ai-plan",
        "content_store_document_type": "press_release",
        "public_timestamp": "2025-01-13T09:30:00+01:00",
        **overrides,
    }


def test_govuk_validates_metadata_and_preserves_separate_timestamps(settings):
    item = make_item()
    items = [
        item, item, make_item(link="//example.invalid/government/news/test"),
        make_item(first_published_at="2025-01-10T02:00:00-04:00", link="/government/news/test-2"),
        make_item(title="Unrelated title"), make_item(content_id="INVALID"), None,
    ]

    def response(request):
        assert request.url.host == "www.gov.uk"
        assert request.url.params["filter_organisations"] == "department-for-science-innovation-and-technology"
        assert request.url.params.get_list("filter_content_store_document_type") == ["press_release", "news_story"]
        return httpx.Response(200, json={"results": items})

    with httpx.Client(transport=httpx.MockTransport(response)) as client:
        adapter = GovUKSearchAdapter(settings, client)
        first, second = adapter.fetch(GOVUK_SEARCH_URL)
        assert first.official_url == first.url == "https://www.gov.uk/government/news/test-ai-plan"
        assert first.external_id == item["content_id"]
        assert first.summary == "Metadata only"
        assert first.source_updated_at == datetime(2025, 1, 13, 8, 30, tzinfo=timezone.utc)
        assert first.published_at is None
        assert second.published_at == datetime(2025, 1, 10, 6, tzinfo=timezone.utc)
        with pytest.raises(AppError) as error:
            adapter.fetch("https://www.gov.uk/api/other")
        assert error.value.code == "FEED_URL_FORBIDDEN"


@pytest.mark.parametrize(("status", "body", "code"), [(429, {}, "FEED_RATE_LIMITED"), (200, [], "FEED_INVALID")])
def test_govuk_invalid_response_is_explicit(settings, status, body, code):
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(status, json=body))) as client:
        with pytest.raises(AppError) as error:
            GovUKSearchAdapter(settings, client).fetch(GOVUK_SEARCH_URL)
    assert error.value.code == code


def test_govuk_db_ingestion_isolates_hf_and_is_idempotent(client, db_session, monkeypatch):
    seed_sources(db_session)
    sources = {row.name: str(row.id) for row in db_session.scalars(select(Source))}
    entry = make_item()

    def respond(request):
        if request.url.host == "huggingface.co":
            raise httpx.ConnectTimeout("TEST ONLY", request=request)
        return httpx.Response(200, json={"results": [entry]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as transport:
        def factory(kind, settings):
            return (GovUKSearchAdapter if kind == "govuk_search" else RSSAdapter)(settings, transport)

        monkeypatch.setattr(ingestion, "get_source_adapter", factory)
        event_count = db_session.scalar(select(func.count()).select_from(Event))
        endpoint = "/api/v1/ingestions"
        gov_id = sources["GOV.UK AI / DSIT"]
        body = {"source_ids": [gov_id, sources["Hugging Face Blog"]]}
        first = client.post(endpoint, json=body)
        assert first.status_code == 200
        assert first.json()["inserted"] == 1
        statuses = {item["source_id"]: item for item in first.json()["results"]}
        assert statuses[gov_id]["status"] == "ok"
        assert statuses[sources["Hugging Face Blog"]]["error"].startswith("FEED_TIMEOUT:")
        duplicate = client.post(endpoint, json={"source_ids": [gov_id]})
        assert duplicate.json()["inserted"] == 0 and duplicate.json()["results"][0]["skipped"] == 1
        row = client.get(f"/api/v1/news?data_mode=live&source_id={gov_id}").json()["items"][0]
        assert row["verification_status"] == "official_source"
        assert row["official_url"] == row["url"] and row["source_category"] == "press_release"
        assert row["published_at"] is None and row["source_updated_at"] and row["event_id"] is None
        assert db_session.scalar(select(func.count()).select_from(Event)) == event_count


def test_third_party_ingestion_does_not_upgrade_to_official(client, db_session, monkeypatch):
    seed_sources(db_session)
    source = db_session.scalar(select(Source).where(Source.name == "Hugging Face Blog"))

    class TestPublisher:
        def fetch(self, feed_url):
            return [SourceArticle(
                str(uuid4()), "TEST ONLY third-party report", "TEST ONLY",
                "https://huggingface.co/blog/test", None, "https://www.gov.uk/government/news/test",
            )]

    monkeypatch.setattr(ingestion, "get_source_adapter", lambda kind, settings: TestPublisher())
    assert client.post("/api/v1/ingestions", json={"source_ids": [str(source.id)]}).json()["inserted"] == 1
    response = client.get(f"/api/v1/news?data_mode=live&source_id={source.id}").json()["items"][0]
    assert response["source_kind"] == "publisher"
    assert response["verification_status"] == "pending"
    assert response["official_url"] is None and response["event_id"] is None
