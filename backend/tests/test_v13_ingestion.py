from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
from sqlalchemy import func, select

from app.adapters.sources import GdeltDocAdapter, GitHubReleaseAdapter, RSSAdapter, parse_retry_after
from app.models import Event, Source
from app.release_catalog import GOOGLE_GENAI
from app.seed import seed_sources
from app.services import ingestion


def release(tag="v1.2.3", **changes):
    return {
        "id": 101, "tag_name": tag, "draft": False, "prerelease": False, "body": "TEST ONLY release body",
        "html_url": f"{GOOGLE_GENAI.page}/tag/{tag}", "published_at": "2025-03-02T04:00:00+02:00",
        **changes,
    }


def test_github_uses_publication_date_and_canonical_allowlist(settings):
    result = [
        release(), release(), release("v1.2.4", prerelease=True),
        release("v1.2.5", html_url="https://example.invalid/tag/v1.2.5"),
        release("v1.2.6", published_at=None, updated_at="2025-01-02T00:00:00Z"),
    ]
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=result))) as transport:
        articles = GitHubReleaseAdapter(settings, transport).fetch(GOOGLE_GENAI.api)
    assert len(articles) == 1
    assert articles[0].published_at == datetime(2025, 3, 2, 2, tzinfo=timezone.utc)
    assert articles[0].official_url == f"{GOOGLE_GENAI.page}/tag/v1.2.3"
    assert "TEST ONLY release body" not in articles[0].summary


def test_release_ingestion_persists_metadata_and_hf_failure_is_isolated(client, db_session, monkeypatch):
    seed_sources(db_session)
    ids = {row.name: str(row.id) for row in db_session.scalars(select(Source))}
    github_id = ids[GOOGLE_GENAI.label]
    hf = ids["Hugging Face Blog"]
    clock = [datetime.now(timezone.utc)]
    calls = []

    def fetch(request):
        calls.append(request.url.host)
        if request.url.host == "huggingface.co":
            raise httpx.ConnectTimeout("TEST ONLY: TLS handshake timed out", request=request)
        return httpx.Response(200, json=[release(id=100 + len(calls))])

    monkeypatch.setattr(ingestion, "utcnow", lambda: clock[0])
    with httpx.Client(transport=httpx.MockTransport(fetch)) as transport:
        monkeypatch.setattr(ingestion, "get_source_adapter", lambda kind, settings:
                            (GitHubReleaseAdapter if kind == "github_releases" else RSSAdapter)(settings, transport))
        events = db_session.scalar(select(func.count()).select_from(Event))
        first = client.post("/api/v1/ingestions", json={"source_ids": [hf, github_id]}).json()
        assert first["inserted"] == 1 and len(calls) == 2
        results = {r["source_id"]: r for r in first["results"]}
        assert results[hf]["error"].startswith("FEED_TIMEOUT") and "连接/TLS" in results[hf]["error"]
        assert results[github_id]["status"] == "ok"
        states = {row["id"]: row for row in client.get("/api/v1/sources").json()}
        assert states[hf]["health"] == "network_error" and states[hf]["last_error_code"] == "FEED_TIMEOUT"
        assert states[hf]["last_success_at"] is None
        cached_hf = client.post("/api/v1/ingestions", json={"source_ids": [hf]}).json()["results"][0]
        assert cached_hf["status"] == "cached" and len(calls) == 2
        second = client.post("/api/v1/ingestions", json={"source_ids": [github_id]}).json()["results"][0]
        assert second["status"] == "cached" and second["next_fetch_at"] and len(calls) == 2
        clock[0] += timedelta(minutes=6)
        third = client.post("/api/v1/ingestions", json={"source_ids": [github_id]}).json()["results"][0]
        assert third["status"] == "ok" and third["inserted"] == 0 and third["skipped"] == 1 and len(calls) == 3
        news = client.get(f"/api/v1/news?source_id={github_id}").json()["items"]
        assert len(news) == 1
        assert news[0]["event_id"] is None and news[0]["official_url"] == news[0]["url"]
        assert news[0]["source_category"] == "software_release"
        assert db_session.scalar(select(func.count()).select_from(Event)) == events


def test_retry_after_supports_seconds_and_http_date():
    now = datetime(2026, 11, 22, 12, tzinfo=timezone.utc)
    expected = now + timedelta(hours=1)
    assert parse_retry_after("3600", now) == parse_retry_after(format_datetime(expected, usegmt=True), now) == expected
    assert parse_retry_after("invalid", now) is None


def test_gdelt_optional_cache_retains_data_and_respects_429(client, db_session, monkeypatch):
    seed_sources(db_session)
    gdelt = db_session.scalar(select(Source).where(Source.adapter_type == "gdelt_doc"))
    clock = [datetime.now(timezone.utc).replace(microsecond=0)]
    calls = []
    retry_at = clock[0] + timedelta(hours=2)

    def fetch(request):
        calls.append(request.url)
        assert request.url.host == "api.gdeltproject.org"
        if len(calls) == 1:
            return httpx.Response(200, json={"articles": [
                {"title": "[TEST ONLY] reported AI release", "url": "https://example.invalid/story#section",
                 "seendate": "20251122T010000Z"},
            ]})
        return httpx.Response(429, headers={"Retry-After": format_datetime(retry_at, usegmt=True)})

    class EmptyControl:
        def fetch(self, feed_url):
            return []

    monkeypatch.setattr(ingestion, "utcnow", lambda: clock[0])
    with httpx.Client(transport=httpx.MockTransport(fetch)) as transport:
        monkeypatch.setattr(ingestion, "get_source_adapter",
                            lambda kind, settings: GdeltDocAdapter(settings, transport) if kind == "gdelt_doc" else EmptyControl())
        assert client.post("/api/v1/ingestions", json={}).status_code == 200
        assert not calls
        body = {"source_ids": [str(gdelt.id)]}
        first = client.post("/api/v1/ingestions", json=body).json()
        assert first["inserted"] == 1 and len(calls) == 1
        clock[0] += timedelta(minutes=11)
        failed = client.post("/api/v1/ingestions", json=body).json()["results"][0]
        assert failed["status"] == "error" and failed["error"].startswith("FEED_RATE_LIMITED")
        assert datetime.fromisoformat(failed["next_fetch_at"]) == retry_at
        state = next(row for row in client.get("/api/v1/sources").json() if row["id"] == str(gdelt.id))
        assert state["health"] == "rate_limited" and state["last_error_code"] == "FEED_RATE_LIMITED"
        assert state["has_cached_news"] is True
        assert datetime.fromisoformat(state["last_success_at"]) == clock[0] - timedelta(minutes=11)
        assert datetime.fromisoformat(state["last_fetched_at"]) == clock[0]
        clock[0] += timedelta(minutes=30)
        cache = client.post("/api/v1/ingestions", json=body).json()["results"][0]
        assert cache["status"] == "cached" and cache["error"] == failed["error"] and len(calls) == 2
        news = client.get(f"/api/v1/news?source_id={gdelt.id}").json()["items"]
        assert len(news) == 1
        assert news[0]["source_kind"] == "aggregator" and news[0]["verification_status"] == "pending"
        assert news[0]["url"] == "https://example.invalid/story"
        assert news[0]["published_at"] is None and news[0]["official_url"] is None


def test_gdelt_without_retry_after_grows_and_caps_cooldown(client, db_session, monkeypatch):
    seed_sources(db_session)
    gdelt = db_session.scalar(select(Source).where(Source.adapter_type == "gdelt_doc"))
    body = {"source_ids": [str(gdelt.id)]}
    clock = [datetime.now(timezone.utc).replace(microsecond=0)]
    serving = [False]
    calls = []

    def fetch(request):
        calls.append(request)
        return httpx.Response(200, json={"articles": []}) if serving[0] else httpx.Response(429)

    monkeypatch.setattr(ingestion, "utcnow", lambda: clock[0])
    with httpx.Client(transport=httpx.MockTransport(fetch)) as transport:
        monkeypatch.setattr(ingestion, "get_source_adapter", lambda kind, settings: GdeltDocAdapter(settings, transport))
        for attempt, minutes in enumerate((30, 60, 120, 240, 240), start=1):
            until = clock[0] + timedelta(minutes=minutes)
            failed = client.post("/api/v1/ingestions", json=body).json()["results"][0]
            assert failed["status"] == "error" and datetime.fromisoformat(failed["next_fetch_at"]) == until
            db_session.expire_all()
            clock[0] = until - timedelta(seconds=1)
            assert client.post("/api/v1/ingestions", json=body).json()["results"][0]["status"] == "cached"
            assert len(calls) == attempt
            clock[0] = until
        serving[0] = True
        assert client.post("/api/v1/ingestions", json=body).json()["results"][0]["status"] == "ok"
        serving[0] = False
        clock[0] += timedelta(minutes=10)
        failed = client.post("/api/v1/ingestions", json=body).json()["results"][0]
        assert datetime.fromisoformat(failed["next_fetch_at"]) == clock[0] + timedelta(minutes=30)
