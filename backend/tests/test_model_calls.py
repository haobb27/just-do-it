"""Offline audit tests; committed fixtures own and clean only UUID-scoped TEST_ONLY rows."""

import hashlib
import json
from concurrent.futures import FIRST_COMPLETED, Future, wait
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Barrier, Thread
from threading import Event as ThreadEvent
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import delete, func, select, text, tuple_
from sqlalchemy import event as sa_event
from sqlalchemy.orm import Session

from app import api
from app.adapters.llm import OpenAICompatibleAdapter
from app.adapters.telemetry import CallTelemetry
from app.config import Settings
from app.errors import AppError
from app.models import (
    Entity,
    Event,
    EventChange,
    Evidence,
    Forecast,
    ImpactRelation,
    ModelCall,
    NewsItem,
    Scenario,
    Source,
    event_entities,
)
from app.schemas import AnalysisOutput, ErrorEnvelope
from app.services import analysis

HTTP_USAGE = {"prompt_tokens": 23, "completion_tokens": 17, "total_tokens": 40}
STUB_USAGE = {"input_tokens": 23, "output_tokens": 17}
WAIT_SECONDS = 15
GRAPH_TABLES = (Event, Entity, EventChange, Evidence, ImpactRelation, Forecast, Scenario, event_entities)


def _count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def _graph_counts(db):
    return {model: _count(db, model) for model in GRAPH_TABLES}


def _calls(db, news_id):
    return list(db.scalars(select(ModelCall).where(ModelCall.news_item_id == news_id)))


def _assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert set(response.json()) == {"error"}
    assert set(response.json()["error"]) == {"code", "message", "request_id"}
    error = ErrorEnvelope.model_validate(response.json()).error
    assert error.code == code
    assert error.message
    UUID(error.request_id)
    assert response.headers["x-request-id"] == error.request_id
    return error


def _assert_finished(call, status, request_id, settings, *, code=None):
    assert call.status == status
    assert call.request_id == request_id
    assert call.provider == settings.llm_provider
    assert call.model_name == settings.llm_model
    assert call.started_at is not None
    assert call.finished_at is not None and call.finished_at >= call.started_at
    assert type(call.duration_ms) is int and call.duration_ms >= 0
    assert call.error_code == code


class _InitOnlySettings(Settings):
    """Exercise the actual fields/validators without reading env, dotenv or secrets."""

    @classmethod
    def settings_customise_sources(
        cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings
    ):
        return (init_settings,)


def test_model_call_cap_defaults_to_zero_without_loading_credentials():
    assert Settings.model_fields["llm_max_calls"].default == 0
    assert _InitOnlySettings(_env_file=None).llm_max_calls == 0


@pytest.mark.parametrize("value", [0, 1, 1000, 1_000_000, "12"])
def test_model_call_cap_accepts_configured_range(value):
    assert _InitOnlySettings(_env_file=None, llm_max_calls=value).llm_max_calls == int(value)


@pytest.mark.parametrize("value", [-1, 1_000_001, 0.5, "not-an-integer"])
def test_model_call_cap_rejects_out_of_range_or_noninteger_values(value):
    with pytest.raises(ValidationError) as error:
        _InitOnlySettings(_env_file=None, llm_max_calls=value)
    assert {tuple(item["loc"]) for item in error.value.errors()} == {("llm_max_calls",)}


@pytest.fixture
def install_http_model(settings, llm_settings, monkeypatch):
    """Never let API adapter selection import an SDK or construct a real transport."""
    with ExitStack() as stack:

        def install(handler):
            for field in ("llm_provider", "llm_base_url", "llm_api_key", "llm_model"):
                setattr(settings, field, getattr(llm_settings, field))
            requests = []

            def capture(request):
                requests.append(request)
                return handler(request)

            client = stack.enter_context(
                httpx.Client(transport=httpx.MockTransport(capture), trust_env=False)
            )
            adapter = OpenAICompatibleAdapter(settings, client)
            monkeypatch.setattr(api, "get_model_adapter", lambda configured_settings: adapter)
            return requests

        yield install


def _completion(content):
    return httpx.Response(
        200,
        json={
            "choices": [{"finish_reason": "stop", "message": {"content": content}}],
            "usage": HTTP_USAGE,
        },
    )


def test_api_zero_cap_never_reaches_transport_or_creates_a_reservation(
    client, db_session, news, settings, analysis_output, install_http_model, model_response
):
    requests = install_http_model(
        lambda request: _completion(model_response(
            json.loads(json.loads(request.content)["messages"][1]["content"]), analysis_output
        ))
    )
    settings.llm_max_calls = 0
    before = _count(db_session, ModelCall)
    graph_before = _graph_counts(db_session)
    status = client.get("/api/v1/status")
    assert status.status_code == 200
    assert status.json()["llm"]["configured"] is True
    assert status.json()["llm"]["zero_call_limit"] is True
    _assert_error(client.post(f"/api/v1/news/{news.id}/analyze"), 429, "LLM_CALL_LIMIT_REACHED")
    assert requests == []
    assert _calls(db_session, news.id) == []
    assert _count(db_session, ModelCall) == before
    assert _graph_counts(db_session) == graph_before


def test_api_success_is_one_audited_attempt_and_cache_survives_zero_cap_and_provider_change(
    client, db_session, news, settings, analysis_output, install_http_model, model_response
):
    requests = install_http_model(
        lambda request: _completion(model_response(
            json.loads(json.loads(request.content)["messages"][1]["content"]), analysis_output
        ))
    )
    before = _count(db_session, ModelCall)
    settings.llm_max_calls = before + 1
    response = client.post(f"/api/v1/news/{news.id}/analyze")
    assert response.status_code == 200, response.text
    event_id = UUID(response.json()["id"])
    db_session.expire_all()
    [call] = _calls(db_session, news.id)
    call_id = call.id
    request_id = response.headers["x-request-id"]
    UUID(request_id)
    _assert_finished(call, "succeeded", request_id, settings)
    assert call.stage == "grounding_and_persistence"
    assert call.usage == {"credits": None, **HTTP_USAGE}
    assert call.diagnostic == {}
    assert db_session.get(Event, event_id).news_item_id == news.id
    assert len(requests) == 1
    assert _count(db_session, ModelCall) == before + 1
    graph_after = _graph_counts(db_session)

    # The API factory remains pinned to our HTTP stub, including the qoder-sdk case.
    for provider in ("openai-compatible", "qoder-sdk", "disabled"):
        settings.llm_max_calls = 0
        settings.llm_provider = provider
        settings.llm_model = "TEST_ONLY_CHANGED_MODEL"
        cached = client.post(f"/api/v1/news/{news.id}/analyze")
        assert cached.status_code == 200, cached.text
        assert cached.json()["id"] == str(event_id)
        assert cached.json()["provider"] == "openai-compatible"
        assert cached.json()["model_name"] == "TEST_ONLY_MODEL"
        assert len(requests) == 1
        db_session.expire_all()
        [unchanged] = _calls(db_session, news.id)
        assert unchanged.id == call_id and unchanged.request_id == request_id
        assert unchanged.provider == "openai-compatible"
        assert unchanged.model_name == "TEST_ONLY_MODEL"
        assert unchanged.status == "succeeded"
        assert _count(db_session, ModelCall) == before + 1
        assert _graph_counts(db_session) == graph_after


def test_cached_event_precedes_a_running_reservation_and_zero_budget(
    client, db_session, news, settings, analysis_output, install_http_model, model_response
):
    requests = install_http_model(
        lambda request: _completion(model_response(
            json.loads(json.loads(request.content)["messages"][1]["content"]), analysis_output
        ))
    )
    cached = analysis.persist_event(
        db_session,
        news,
        analysis_output,
        provider="TEST_ONLY_OLD_PROVIDER",
        model_name="TEST_ONLY_OLD_MODEL",
    )
    cached_id = cached.id
    reservation = ModelCall(
        news_item_id=news.id,
        provider="qoder-sdk",
        model_name="TEST_ONLY_UNFINISHED_MODEL",
        status="running",
    )
    db_session.add(reservation)
    db_session.flush()
    before = _count(db_session, ModelCall)
    settings.llm_max_calls = 0
    response = client.post(f"/api/v1/news/{news.id}/analyze")
    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(cached_id)
    assert requests == []
    assert _count(db_session, ModelCall) == before
    db_session.refresh(reservation)
    assert reservation.status == "running" and reservation.finished_at is None


@pytest.mark.parametrize(
    ("mode", "status", "code", "stage", "usage"),
    [
        ("timeout", 504, "LLM_TIMEOUT", "http_request", {"credits": None}),
        ("http", 502, "LLM_HTTP_ERROR", "http_request", {"credits": None}),
        ("invalid", 502, "LLM_INVALID_OUTPUT", "output_validation", {"credits": None, **HTTP_USAGE}),
        (
            "grounding",
            502,
            "ANALYSIS_UNGROUNDED_EVIDENCE",
            "grounding_and_persistence",
            {"credits": None, **HTTP_USAGE},
        ),
    ],
)
def test_api_failed_attempt_keeps_usage_and_request_correlation_and_cannot_refund_slot(
    client,
    db_session,
    news,
    settings,
    analysis_output,
    install_http_model,
    model_response,
    monkeypatch,
    mode,
    status,
    code,
    stage,
    usage,
):
    payload = analysis_output.model_dump(mode="json")
    if mode == "grounding":
        payload["evidence"][0]["quote"] = "TEST_ONLY fabricated quote absent from source"

    def handler(request):
        if mode == "timeout":
            raise httpx.ReadTimeout("TEST_ONLY timeout", request=request)
        if mode == "http":
            return httpx.Response(503, text="TEST_ONLY unavailable")
        source = json.loads(json.loads(request.content)["messages"][1]["content"])
        return _completion("not JSON" if mode == "invalid" else model_response(source, analysis_output))

    if mode == "grounding":
        original_analyze = OpenAICompatibleAdapter.analyze

        def analyze_with_bad_evidence(adapter, source):
            original_analyze(adapter, source)  # Keep HTTP usage and the single attempted request.
            return AnalysisOutput.model_validate(payload)

        # Inject after conversion to exercise the final grounding guard.
        monkeypatch.setattr(OpenAICompatibleAdapter, "analyze", analyze_with_bad_evidence)

    requests = install_http_model(handler)
    before = _count(db_session, ModelCall)
    graph_before = _graph_counts(db_session)
    settings.llm_max_calls = before + 1
    response = client.post(f"/api/v1/news/{news.id}/analyze")
    error = _assert_error(response, status, code)
    db_session.expire_all()
    [call] = _calls(db_session, news.id)
    call_id = call.id
    _assert_finished(call, "failed", error.request_id, settings, code=code)
    assert call.stage == stage
    assert call.usage == usage
    assert call.diagnostic["exceptions"]
    assert len(requests) == 1, "A failed or invalid response must not be retried automatically"
    assert _graph_counts(db_session) == graph_before
    assert db_session.scalar(select(Event).where(Event.news_item_id == news.id)) is None

    retry = client.post(f"/api/v1/news/{news.id}/analyze")
    retry_error = _assert_error(retry, 429, "LLM_CALL_LIMIT_REACHED")
    assert retry_error.request_id != error.request_id
    db_session.expire_all()
    [unchanged] = _calls(db_session, news.id)
    assert unchanged.id == call_id and unchanged.request_id == error.request_id
    assert unchanged.status == "failed" and unchanged.usage == usage
    assert _count(db_session, ModelCall) == before + 1
    assert _graph_counts(db_session) == graph_before
    assert len(requests) == 1


@pytest.mark.parametrize("provider", ["disabled", "openai-compatible", "qoder-sdk"])
@pytest.mark.parametrize("status", ["running", "succeeded", "failed", "interrupted"])
def test_every_provider_and_status_consumes_the_cumulative_database_budget(
    client, db_session, news, source, settings, analysis_output, install_http_model, model_response, provider, status
):
    requests = install_http_model(
        lambda request: _completion(model_response(
            json.loads(json.loads(request.content)["messages"][1]["content"]), analysis_output
        ))
    )
    baseline = _count(db_session, ModelCall)
    historical_news = NewsItem(
        source_id=source.id,
        external_id=uuid4().hex,
        title="TEST_ONLY historical attempt",
        summary="TEST_ONLY historical attempt",
        url=f"https://example.invalid/{uuid4().hex}",
        domain="ai",
        is_demo=False,
    )
    db_session.add(historical_news)
    db_session.flush()
    old = datetime(2001, 1, 1, tzinfo=timezone.utc)
    historical = ModelCall(
        news_item_id=historical_news.id,
        provider=provider,
        model_name="TEST_ONLY_OLD_MODEL",
        status=status,
        started_at=old,
        finished_at=None if status == "running" else old,
    )
    db_session.add(historical)
    db_session.flush()
    settings.llm_max_calls = baseline + 1
    _assert_error(client.post(f"/api/v1/news/{news.id}/analyze"), 429, "LLM_CALL_LIMIT_REACHED")
    assert requests == []
    assert _calls(db_session, news.id) == []
    assert _count(db_session, ModelCall) == baseline + 1
    db_session.refresh(historical)
    assert (historical.provider, historical.status, historical.started_at) == (provider, status, old)


@pytest.mark.parametrize("exhausted", [False, True])
def test_running_news_blocks_before_transport_and_even_before_exhausted_budget(
    client, db_session, news, settings, analysis_output, install_http_model, model_response, exhausted
):
    requests = install_http_model(
        lambda request: _completion(model_response(
            json.loads(json.loads(request.content)["messages"][1]["content"]), analysis_output
        ))
    )
    reservation = ModelCall(
        news_item_id=news.id,
        provider="qoder-sdk",
        model_name="TEST_ONLY_PREVIOUS_PROCESS",
        status="running",
        started_at=datetime(2001, 1, 1, tzinfo=timezone.utc),
    )
    db_session.add(reservation)
    db_session.flush()
    before = _count(db_session, ModelCall)
    settings.llm_max_calls = 0 if exhausted else before + 1
    _assert_error(client.post(f"/api/v1/news/{news.id}/analyze"), 409, "ANALYSIS_IN_PROGRESS")
    assert requests == []
    assert _count(db_session, ModelCall) == before
    db_session.refresh(reservation)
    assert reservation.status == "running" and reservation.finished_at is None
    assert reservation.usage == {} and reservation.stage == "reserved"


def _set_transaction_deadline(session, transaction, connection):
    # Every new transaction, including those after the reservation commit, is bounded.
    connection.exec_driver_sql("SET LOCAL statement_timeout = '5000ms'")
    connection.exec_driver_sql("SET LOCAL lock_timeout = '5000ms'")


@contextmanager
def _independent_session(pg_engine):
    with Session(pg_engine) as db:
        sa_event.listen(db, "after_begin", _set_transaction_deadline)
        yield db


@dataclass
class _CommittedCase:
    source_id: UUID
    news_ids: tuple[UUID, UUID]
    output: AnalysisOutput


@pytest.fixture
def committed_case(pg_engine, article_data, analysis_output):
    """Do not use db_session's outer transaction: workers must see committed rows."""
    case = _CommittedCase(uuid4(), (uuid4(), uuid4()), analysis_output.model_copy(deep=True))
    tag = uuid4().hex
    for index, entity in enumerate(case.output.entities):
        entity.name = f"TEST_ONLY_model_calls_{tag}_{index}"
    entity_keys = [(item.name, item.entity_type, "ai") for item in case.output.entities]
    try:
        with _independent_session(pg_engine) as db:
            db.add(
                Source(
                    id=case.source_id,
                    name=f"TEST_ONLY_model_calls_{tag}",
                    adapter_type="rss",
                    source_kind="official",
                    feed_url=f"https://example.invalid/{tag}/feed",
                    website_url="https://example.invalid",
                    usage_notes="TEST_ONLY committed race fixture",
                    enabled=False,
                )
            )
            db.flush()
            for news_id in case.news_ids:
                db.add(
                    NewsItem(
                        id=news_id,
                        source_id=case.source_id,
                        external_id=news_id.hex,
                        title=f"TEST_ONLY {tag} {article_data['title']}",
                        summary=article_data["summary"],
                        url=f"https://example.invalid/test-only/{news_id}",
                        domain="ai",
                        is_demo=False,
                    )
                )
            db.commit()
        yield case
    finally:
        with _independent_session(pg_engine) as db:
            # Cleanup must use only this fixture's generated identities.
            call_ids = list(db.scalars(select(ModelCall.id).where(ModelCall.news_item_id.in_(case.news_ids))))
            event_ids = list(db.scalars(select(Event.id).where(Event.news_item_id.in_(case.news_ids))))
            entity_ids = list(
                db.scalars(
                    select(Entity.id).where(
                        tuple_(Entity.name, Entity.entity_type, Entity.domain).in_(entity_keys)
                    )
                )
            )
            db.execute(delete(event_entities).where(event_entities.c.event_id.in_(event_ids)))
            # Event-owned evidence, changes and impacts have ON DELETE CASCADE.
            db.execute(delete(Event).where(Event.id.in_(event_ids)))
            db.execute(delete(ModelCall).where(ModelCall.id.in_(call_ids)))
            db.execute(delete(NewsItem).where(NewsItem.id.in_(case.news_ids)))
            db.execute(delete(Entity).where(Entity.id.in_(entity_ids)))
            db.execute(delete(Source).where(Source.id == case.source_id))
            db.commit()


class _OfflineAdapter:
    def __init__(self, output, *, before=None, error=None):
        self.output = output
        self.before = before
        self.error = error
        self.telemetry = CallTelemetry()
        self.calls = []

    def analyze(self, source):
        self.calls.append(source["news_item_id"])
        self.telemetry = CallTelemetry(stage="test_adapter")
        self.telemetry.capture_usage(STUB_USAGE, credits=1.25)
        if self.before is not None:
            self.before(source)
        if self.error is not None:
            raise self.error
        payload = self.output.model_dump(mode="json")
        for evidence in payload["evidence"]:
            evidence["url"] = source["url"]
        return AnalysisOutput.model_validate(payload)


class _SimulatedCrash(BaseException):
    """Bypass Exception handlers without killing the test process or any connection."""


def test_existing_sdk_diagnostic_counts_toward_single_analysis_allowance(
    pg_engine, committed_case, llm_settings
):
    with _independent_session(pg_engine) as db:
        baseline = _count(db, ModelCall)
        historical = ModelCall(
            news_item_id=committed_case.news_ids[0], provider="qoder-sdk", model_name="TEST_ONLY_MODEL",
            status="succeeded", stage="complete", finished_at=datetime.now(timezone.utc),
            diagnostic={"purpose": "sdk_probe"}, usage={"credits": 0.1},
        )
        db.add(historical)
        db.commit()
        historical_id = historical.id

    adapter = _OfflineAdapter(committed_case.output)
    llm_settings.llm_max_calls = baseline + 1
    with _independent_session(pg_engine) as db:
        with pytest.raises(AppError) as error:
            analysis.analyze_news(db, db.get(NewsItem, committed_case.news_ids[1]), adapter, llm_settings)
        assert error.value.code == "LLM_CALL_LIMIT_REACHED"
        assert adapter.calls == []
        assert _count(db, ModelCall) == baseline + 1

    try:
        llm_settings.llm_max_calls = baseline + 2
        with _independent_session(pg_engine) as db:
            saved = analysis.analyze_news(db, db.get(NewsItem, committed_case.news_ids[1]), adapter, llm_settings)
            event_id = saved.id
    finally:
        llm_settings.llm_max_calls = 0

    with _independent_session(pg_engine) as db:
        original = db.get(ModelCall, historical_id)
        assert original.status == "succeeded" and original.diagnostic == {"purpose": "sdk_probe"}
        assert original.usage == {"credits": 0.1}
        assert _count(db, ModelCall) == baseline + 2
        cached = analysis.analyze_news(db, db.get(NewsItem, committed_case.news_ids[1]), adapter, llm_settings)
        assert cached.id == event_id
        with pytest.raises(AppError) as error:
            analysis.analyze_news(db, db.get(NewsItem, committed_case.news_ids[0]), adapter, llm_settings)
        assert error.value.code == "LLM_CALL_LIMIT_REACHED"
        assert _count(db, ModelCall) == baseline + 2
    assert adapter.calls == [str(committed_case.news_ids[1])]


def _assert_reserved(db, news_id, request_id, settings):
    [call] = _calls(db, news_id)
    assert call.status == "running" and call.stage == "reserved"
    assert call.request_id == request_id
    assert call.provider == settings.llm_provider and call.model_name == settings.llm_model
    assert call.started_at is not None
    assert call.finished_at is None and call.duration_ms is None
    assert call.error_code is None and call.usage == {} and call.diagnostic == {}
    assert db.scalar(select(Event).where(Event.news_item_id == news_id)) is None
    return call.id


@pytest.mark.parametrize("outcome", ["succeeded", "failed", "grounding", "crash"])
def test_reservation_is_visible_before_adapter_and_budget_survives_fresh_sessions(
    pg_engine, committed_case, llm_settings, outcome
):
    case = committed_case
    request_id = str(uuid4())
    with _independent_session(pg_engine) as observer:
        baseline = _count(observer, ModelCall)
        graph_before = _graph_counts(observer)
    llm_settings.llm_max_calls = baseline + 1
    observed_ids = []

    def inspect_reservation(source):
        # This must be a genuinely separate connection, not a savepoint sibling.
        with _independent_session(pg_engine) as observer:
            observed_ids.append(_assert_reserved(observer, case.news_ids[0], request_id, llm_settings))
            assert _count(observer, ModelCall) == baseline + 1
            assert _graph_counts(observer) == graph_before

    output = case.output.model_copy(deep=True)
    if outcome == "grounding":
        output.evidence[0].quote = "TEST_ONLY fabricated quote absent from source"
    failure = {
        "failed": AppError("TEST_ONLY_FAILURE", "TEST_ONLY adapter failure", 502),
        "crash": _SimulatedCrash("TEST_ONLY abrupt exit"),
    }.get(outcome)
    adapter = _OfflineAdapter(output, before=inspect_reservation, error=failure)
    expected_code = "ANALYSIS_UNGROUNDED_EVIDENCE" if outcome == "grounding" else "TEST_ONLY_FAILURE"
    with _independent_session(pg_engine) as db:
        news = db.get(NewsItem, case.news_ids[0])
        if outcome == "succeeded":
            event_id = analysis.analyze_news(db, news, adapter, llm_settings, request_id=request_id).id
        elif outcome == "crash":
            with pytest.raises(_SimulatedCrash):
                analysis.analyze_news(db, news, adapter, llm_settings, request_id=request_id)
        else:
            with pytest.raises(AppError) as error:
                analysis.analyze_news(db, news, adapter, llm_settings, request_id=request_id)
            assert (error.value.code, error.value.status_code) == (expected_code, 502)
    assert adapter.calls == [str(case.news_ids[0])]
    assert len(observed_ids) == 1

    with _independent_session(pg_engine) as fresh:
        [call] = _calls(fresh, case.news_ids[0])
        assert call.id == observed_ids[0]
        assert _count(fresh, ModelCall) == baseline + 1
        if outcome == "crash":
            _assert_reserved(fresh, case.news_ids[0], request_id, llm_settings)
            assert _graph_counts(fresh) == graph_before
        else:
            _assert_finished(
                call,
                "succeeded" if outcome == "succeeded" else "failed",
                request_id,
                llm_settings,
                code=None if outcome == "succeeded" else expected_code,
            )
            assert call.usage == {**STUB_USAGE, "credits": 1.25, "credits_source": "sdk_result"}
            assert call.stage == ("test_adapter" if outcome == "failed" else "grounding_and_persistence")
            if outcome == "succeeded":
                assert call.diagnostic == {}
                assert fresh.get(Event, event_id).news_item_id == case.news_ids[0]
            else:
                assert call.diagnostic["exceptions"]
                assert _graph_counts(fresh) == graph_before

    # A fresh adapter and Session cannot reset the per-database counter.
    blocked = _OfflineAdapter(case.output)
    with _independent_session(pg_engine) as fresh:
        with pytest.raises(AppError) as error:
            analysis.analyze_news(fresh, fresh.get(NewsItem, case.news_ids[1]), blocked, llm_settings)
        assert (error.value.code, error.value.status_code) == ("LLM_CALL_LIMIT_REACHED", 429)
    with _independent_session(pg_engine) as fresh:
        same_news = fresh.get(NewsItem, case.news_ids[0])
        if outcome == "succeeded":
            llm_settings.llm_max_calls = 0
            llm_settings.llm_provider = "qoder-sdk"
            llm_settings.llm_model = "TEST_ONLY_CHANGED_MODEL"
            assert analysis.analyze_news(fresh, same_news, blocked, llm_settings).id == event_id
        else:
            # Crashed reservations outrank even the default-off cap, indefinitely.
            if outcome == "crash":
                llm_settings.llm_max_calls = 0
            with pytest.raises(AppError) as error:
                analysis.analyze_news(fresh, same_news, blocked, llm_settings)
            expected = (
                ("ANALYSIS_IN_PROGRESS", 409) if outcome == "crash" else ("LLM_CALL_LIMIT_REACHED", 429)
            )
            assert (error.value.code, error.value.status_code) == expected
    assert blocked.calls == []
    with _independent_session(pg_engine) as fresh:
        assert _count(fresh, ModelCall) == baseline + 1
        assert _calls(fresh, case.news_ids[1]) == []
        [call] = _calls(fresh, case.news_ids[0])
        assert call.id == observed_ids[0] and call.request_id == request_id
        assert call.status == {"grounding": "failed", "crash": "running"}.get(outcome, outcome)


@pytest.mark.parametrize("fail_after_graph_flush", [False, True])
def test_graph_and_success_audit_are_atomic_and_failure_rolls_back_the_whole_graph(
    pg_engine, committed_case, llm_settings, monkeypatch, fail_after_graph_flush
):
    case = committed_case
    request_id = str(uuid4())
    with _independent_session(pg_engine) as observer:
        baseline = _count(observer, ModelCall)
        graph_before = _graph_counts(observer)
    llm_settings.llm_max_calls = baseline + 1
    original_finish = analysis.finish_call
    observed_uncommitted_success = []
    adapter = _OfflineAdapter(case.output)

    with _independent_session(pg_engine) as db:

        def finish_with_visibility_check(call, used_adapter, started, status, error_code=None):
            original_finish(call, used_adapter, started, status, error_code)
            if status != "succeeded":
                return
            db.flush()
            [local_event] = list(db.scalars(select(Event).where(Event.news_item_id == case.news_ids[0])))
            observed_uncommitted_success.append(local_event.id)
            assert len(local_event.entities) == len(case.output.entities)
            for model, expected in (
                (EventChange, len(case.output.changes)),
                (Evidence, len(case.output.evidence)),
                (ImpactRelation, len(case.output.impacts)),
            ):
                assert (
                    db.scalar(select(func.count()).select_from(model).where(model.event_id == local_event.id))
                    == expected
                )
            assert db.get(ModelCall, call.id).status == "succeeded"
            with _independent_session(pg_engine) as observer:
                _assert_reserved(observer, case.news_ids[0], request_id, llm_settings)
                assert _graph_counts(observer) == graph_before
            if fail_after_graph_flush:
                raise RuntimeError("TEST_ONLY failure after graph and success audit flush")

        monkeypatch.setattr(analysis, "finish_call", finish_with_visibility_check)
        news = db.get(NewsItem, case.news_ids[0])
        if fail_after_graph_flush:
            with pytest.raises(RuntimeError, match="TEST_ONLY failure after graph"):
                analysis.analyze_news(db, news, adapter, llm_settings, request_id=request_id)
        else:
            analysis.analyze_news(db, news, adapter, llm_settings, request_id=request_id)

    assert len(observed_uncommitted_success) == 1
    assert adapter.calls == [str(case.news_ids[0])]
    with _independent_session(pg_engine) as observer:
        [call] = _calls(observer, case.news_ids[0])
        _assert_finished(
            call,
            "failed" if fail_after_graph_flush else "succeeded",
            request_id,
            llm_settings,
            code="ANALYSIS_INTERNAL_ERROR" if fail_after_graph_flush else None,
        )
        assert call.stage == "grounding_and_persistence"
        assert call.usage == {**STUB_USAGE, "credits": 1.25, "credits_source": "sdk_result"}
        assert _count(observer, ModelCall) == baseline + 1
        if fail_after_graph_flush:
            assert call.diagnostic["exceptions"] == [{"type": "RuntimeError"}]
            assert _graph_counts(observer) == graph_before
            assert observer.get(Event, observed_uncommitted_success[0]) is None
        else:
            assert call.diagnostic == {}
            saved = observer.get(Event, observed_uncommitted_success[0])
            assert saved.news_item_id == case.news_ids[0]
            assert len(saved.entities) == len(case.output.entities)
            assert len(saved.evidence) == len(case.output.evidence)


def test_post_commit_refresh_failure_preserves_successful_audit(
    pg_engine, committed_case, llm_settings, monkeypatch
):
    with _independent_session(pg_engine) as db:
        llm_settings.llm_max_calls = _count(db, ModelCall) + 1
        adapter = _OfflineAdapter(committed_case.output)

        def fail_refresh(instance, *args, **kwargs):
            raise RuntimeError("TEST_ONLY post-commit read failure")

        monkeypatch.setattr(db, "refresh", fail_refresh)
        with pytest.raises(RuntimeError, match="post-commit read failure"):
            analysis.analyze_news(db, db.get(NewsItem, committed_case.news_ids[0]), adapter, llm_settings)
    with _independent_session(pg_engine) as observer:
        [call] = _calls(observer, committed_case.news_ids[0])
        assert call.status == "succeeded" and call.error_code is None
        assert observer.scalar(select(Event).where(Event.news_item_id == call.news_item_id)) is not None
    assert len(adapter.calls) == 1


def test_failed_commit_never_logs_uncommitted_success(
    pg_engine, committed_case, llm_settings, monkeypatch, caplog
):
    with _independent_session(pg_engine) as db:
        llm_settings.llm_max_calls = _count(db, ModelCall) + 1
        adapter = _OfflineAdapter(committed_case.output)
        commit = db.commit
        commits = 0

        def fail_graph_commit():
            nonlocal commits
            commits += 1
            if commits == 2:
                raise RuntimeError("TEST_ONLY graph commit failure")
            commit()

        monkeypatch.setattr(db, "commit", fail_graph_commit)
        with caplog.at_level("INFO", logger="futurelens"):
            with pytest.raises(RuntimeError, match="graph commit failure"):
                analysis.analyze_news(db, db.get(NewsItem, committed_case.news_ids[0]), adapter, llm_settings)
    records = [json.loads(record.message) for record in caplog.records if record.name == "futurelens"]
    assert [entry["status"] for entry in records if entry.get("event") == "model_call_finished"] == ["failed"]
    with _independent_session(pg_engine) as observer:
        [call] = _calls(observer, committed_case.news_ids[0])
        assert call.status == "failed"
        assert observer.scalar(select(Event).where(Event.news_item_id == call.news_item_id)) is None
    assert commits == 3 and len(adapter.calls) == 1


def test_reservation_commit_failure_never_invokes_adapter(
    pg_engine, committed_case, llm_settings, monkeypatch
):
    with _independent_session(pg_engine) as db:
        baseline = _count(db, ModelCall)
        llm_settings.llm_max_calls = baseline + 1
        adapter = _OfflineAdapter(committed_case.output)

        def fail_commit():
            raise RuntimeError("TEST_ONLY reservation write failure")

        monkeypatch.setattr(db, "commit", fail_commit)
        with pytest.raises(RuntimeError, match="reservation write failure"):
            analysis.analyze_news(db, db.get(NewsItem, committed_case.news_ids[0]), adapter, llm_settings)
    with _independent_session(pg_engine) as observer:
        assert _count(observer, ModelCall) == baseline
        assert _calls(observer, committed_case.news_ids[0]) == []
    assert adapter.calls == []


def test_failed_audit_write_keeps_running_reservation_and_safe_usage_log(
    pg_engine, committed_case, llm_settings, monkeypatch, caplog
):
    with _independent_session(pg_engine) as db:
        llm_settings.llm_max_calls = _count(db, ModelCall) + 1
        adapter = _OfflineAdapter(
            committed_case.output, error=AppError("TEST_ONLY_FAILURE", "TEST_ONLY failure", 502)
        )
        commit = db.commit
        commits = 0

        def fail_audit_commit():
            nonlocal commits
            commits += 1
            if commits > 1:
                raise RuntimeError("TEST_ONLY audit database failure")
            commit()

        monkeypatch.setattr(db, "commit", fail_audit_commit)
        with caplog.at_level("ERROR", logger="futurelens"):
            with pytest.raises(AppError, match="TEST_ONLY failure"):
                analysis.analyze_news(db, db.get(NewsItem, committed_case.news_ids[0]), adapter, llm_settings)
    records = [json.loads(record.message) for record in caplog.records if record.name == "futurelens"]
    [record] = [entry for entry in records if entry.get("event") == "model_call_audit_write_failed"]
    assert record["usage"]["credits"] == 1.25
    assert "TEST_ONLY failure" not in json.dumps(record)
    with _independent_session(pg_engine) as observer:
        [call] = _calls(observer, committed_case.news_ids[0])
        assert call.status == "running"
        with pytest.raises(AppError) as error:
            analysis.analyze_news(observer, observer.get(NewsItem, call.news_item_id), adapter, llm_settings)
        assert error.value.code == "ANALYSIS_IN_PROGRESS"
    assert commits == 2 and len(adapter.calls) == 1


@pytest.mark.parametrize("fails", [False, True])
def test_sdk_probe_shares_durable_budget_without_creating_analysis(
    pg_engine, committed_case, llm_settings, monkeypatch, fails
):
    from app.adapters.qoder import QoderSDKAdapter

    settings = llm_settings.model_copy(update={"llm_provider": "qoder-sdk", "llm_model": "TEST_ONLY_MODEL"})
    adapter = QoderSDKAdapter(settings)
    calls = []

    def fake_probe():
        calls.append(True)
        adapter.telemetry = CallTelemetry(stage="complete")
        adapter.telemetry.capture_usage({"output_tokens": 1}, credits=0.1)
        if fails:
            raise AppError("TEST_ONLY_SDK_FAILURE", "TEST_ONLY failure", 502)
        return "OK"

    monkeypatch.setattr(adapter, "probe", fake_probe)
    with _independent_session(pg_engine) as db:
        baseline = _count(db, ModelCall)
        graph_before = _graph_counts(db)
        settings.llm_max_calls = 0
        with pytest.raises(AppError) as error:
            analysis.probe_sdk(db, db.get(NewsItem, committed_case.news_ids[0]), adapter, settings, request_id=str(uuid4()))
        assert error.value.code == "LLM_CALL_LIMIT_REACHED" and calls == []
        db.rollback()
        settings.llm_max_calls = baseline + 1
        try:
            if fails:
                with pytest.raises(AppError) as error:
                    analysis.probe_sdk(db, db.get(NewsItem, committed_case.news_ids[0]), adapter, settings, request_id=str(uuid4()))
                assert error.value.code == "TEST_ONLY_SDK_FAILURE"
            else:
                assert analysis.probe_sdk(db, db.get(NewsItem, committed_case.news_ids[0]), adapter, settings, request_id=str(uuid4())) == "OK"
        finally:
            settings.llm_max_calls = 0
    with _independent_session(pg_engine) as db:
        [call] = _calls(db, committed_case.news_ids[0])
        assert call.status == ("failed" if fails else "succeeded")
        assert call.diagnostic["purpose"] == "sdk_probe"
        assert call.usage["credits"] == 0.1
        assert _graph_counts(db) == graph_before
        assert _count(db, ModelCall) == baseline + 1
        settings.llm_max_calls = baseline + 1
        with pytest.raises(AppError) as error:
            analysis.probe_sdk(db, db.get(NewsItem, committed_case.news_ids[1]), adapter, settings, request_id=str(uuid4()))
        assert error.value.code == "LLM_CALL_LIMIT_REACHED"
        assert calls == [True]
        db.rollback()
        settings.llm_max_calls = 0
        with pytest.raises(AppError) as error:
            analysis.probe_sdk(db, db.get(NewsItem, committed_case.news_ids[1]), adapter, settings, request_id=str(uuid4()))
        assert error.value.code == "LLM_CALL_LIMIT_REACHED" and calls == [True]


def test_real_per_news_lock_blocks_before_zero_budget_without_a_reservation(
    pg_engine, committed_case, llm_settings
):
    news_id = committed_case.news_ids[0]
    adapter = _OfflineAdapter(committed_case.output)
    llm_settings.llm_max_calls = 0
    lock_id = int.from_bytes(hashlib.sha256(str(news_id).encode()).digest()[:8], signed=True)
    with _independent_session(pg_engine) as holder:
        assert holder.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": lock_id})
        with _independent_session(pg_engine) as contender:
            with pytest.raises(AppError) as error:
                analysis.analyze_news(contender, contender.get(NewsItem, news_id), adapter, llm_settings)
            assert (error.value.code, error.value.status_code) == ("ANALYSIS_IN_PROGRESS", 409)
            assert _calls(contender, news_id) == []
    assert adapter.calls == []


@pytest.mark.parametrize("same_news", [False, True], ids=["different-news-cap-one", "same-news-no-duplicate"])
def test_real_postgres_concurrent_attempts_do_not_overspend_or_duplicate(
    pg_engine, committed_case, llm_settings, same_news
):
    case = committed_case
    with _independent_session(pg_engine) as observer:
        baseline = _count(observer, ModelCall)
    # Same-news gets two free slots so only news exclusion, not the cap, can stop it.
    llm_settings.llm_max_calls = baseline + (2 if same_news else 1)
    start = Barrier(3, timeout=WAIT_SECONDS)
    adapter_entered = ThreadEvent()
    release_adapter = ThreadEvent()
    lock_arrivals = [ThreadEvent(), ThreadEvent()]
    connection_workers = {}
    request_ids = [str(uuid4()), str(uuid4())]
    futures = [Future(), Future()]

    def hold_adapter(source):
        adapter_entered.set()
        assert release_adapter.wait(WAIT_SECONDS), "Timed out waiting to release TEST_ONLY adapter"

    adapters = [_OfflineAdapter(case.output, before=hold_adapter) for _ in range(2)]

    def watch_global_lock(connection, cursor, statement, parameters, context, executemany):
        if "pg_advisory_xact_lock(20901, 1)" in statement:
            index = connection_workers.get(id(connection))
            if index is not None:
                lock_arrivals[index].set()

    def worker(index):
        try:
            with _independent_session(pg_engine) as db:
                connection_workers[id(db.connection())] = index
                news_id = case.news_ids[0 if same_news else index]
                news = db.get(NewsItem, news_id)
                start.wait()
                try:
                    result = analysis.analyze_news(
                        db, news, adapters[index], llm_settings, request_id=request_ids[index]
                    )
                    outcome = ("succeeded", 200, result.id)
                except AppError as error:
                    outcome = (error.code, error.status_code, None)
            futures[index].set_result(outcome)
        except BaseException as error:
            futures[index].set_exception(error)

    threads = [Thread(target=worker, args=(index,), daemon=True) for index in range(2)]
    sa_event.listen(pg_engine, "before_cursor_execute", watch_global_lock)
    try:
        # Different-news workers both queue on the real two-int global lock before
        # either can count/reserve. No advisory-lock return value is mocked.
        with _independent_session(pg_engine) as holder:
            if not same_news:
                holder.execute(text("SELECT pg_advisory_xact_lock(20901, 1)"))
            for thread in threads:
                thread.start()
            start.wait()
            if not same_news:
                for arrived in lock_arrivals:
                    assert arrived.wait(WAIT_SECONDS), "Worker never reached the real global lock"
                holder.commit()
            assert adapter_entered.wait(WAIT_SECONDS), "No worker entered the TEST_ONLY adapter"
            done, _ = wait(futures, timeout=WAIT_SECONDS, return_when=FIRST_COMPLETED)
            assert len(done) == 1, "Exactly one contender must finish while the winner is held"
            [rejected] = list(done)
            expected = (
                ("ANALYSIS_IN_PROGRESS", 409, None) if same_news else ("LLM_CALL_LIMIT_REACHED", 429, None)
            )
            assert rejected.result() == expected
            with _independent_session(pg_engine) as observer:
                own_calls = list(
                    observer.scalars(select(ModelCall).where(ModelCall.news_item_id.in_(case.news_ids)))
                )
                assert len(own_calls) == 1 and own_calls[0].status == "running"
                assert _count(observer, ModelCall) == baseline + 1
            assert sum(len(adapter.calls) for adapter in adapters) == 1
    finally:
        release_adapter.set()
        start.abort()
        for thread in threads:
            if thread.ident is not None:
                thread.join(timeout=WAIT_SECONDS)
        sa_event.remove(pg_engine, "before_cursor_execute", watch_global_lock)
        assert all(not thread.is_alive() for thread in threads), "TEST_ONLY worker exceeded its deadline"

    outcomes = [future.result(timeout=WAIT_SECONDS) for future in futures]
    assert sum(outcome[0] == "succeeded" for outcome in outcomes) == 1
    assert sum(len(adapter.calls) for adapter in adapters) == 1
    winner = next(index for index, outcome in enumerate(outcomes) if outcome[0] == "succeeded")
    with _independent_session(pg_engine) as observer:
        own_calls = list(observer.scalars(select(ModelCall).where(ModelCall.news_item_id.in_(case.news_ids))))
        [call] = own_calls
        _assert_finished(call, "succeeded", request_ids[winner], llm_settings)
        assert _count(observer, ModelCall) == baseline + 1
        own_events = list(observer.scalars(select(Event).where(Event.news_item_id.in_(case.news_ids))))
        [saved_event] = own_events
        assert saved_event.id == outcomes[winner][2]
        assert saved_event.news_item_id == call.news_item_id
