"""Test-only fixtures: no live HTTP, no SQLite, no schema creation or deletion."""

import importlib
import json
import os
import re
from copy import deepcopy
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app import config, database
from app.config import Settings
from app.evidence import evidence_candidates
from app.models import NewsItem, Source
from app.schemas import AnalysisOutput


@pytest.fixture(autouse=True)
def forbid_live_http(monkeypatch):
    """Only MockTransport/TestClient transports may handle HTTP in these tests."""

    def forbidden(*args, **kwargs):
        raise AssertionError("Live HTTP is forbidden; use a test-only httpx.MockTransport")

    async def forbidden_async(*args, **kwargs):
        forbidden()

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden_async)


@pytest.fixture
def settings():
    # Explicit values keep developer .env/API credentials out of all test requests.
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg://unused:unused@127.0.0.1/futurelens_test_unused",
        llm_provider="disabled",
        llm_base_url="",
        llm_api_key="",
        qoder_access_token="",
        llm_model="",
        llm_timeout_seconds=1,
        llm_max_tokens=1000,
        llm_max_calls=1000,
        feed_timeout_seconds=1,
        feed_max_bytes=4000,
        feed_max_items=30,
        allow_demo=True,
        allowed_origins=["http://localhost:3000"],
        demo_access_username="test-user",
        demo_access_password="TEST_ONLY_ACCESS_PASSWORD_32_CHARACTERS",
        demo_allowed_hosts=["testserver", "localhost", "127.0.0.1", "[::1]"],
        team_key_file=None,
        auto_sync_interval_minutes=0,
        log_level="WARNING",
    )


@pytest.fixture
def llm_settings(settings):
    # These are deliberately fake credentials for MockTransport only.
    return settings.model_copy(
        update={
            "llm_provider": "openai-compatible",
            "llm_base_url": "https://llm.invalid/v1",
            "llm_model": "TEST_ONLY_MODEL",
            "llm_api_key": SecretStr("TEST_ONLY_FAKE_KEY_DO_NOT_USE"),
        }
    )


@pytest.fixture
def article_data():
    return {
        "news_item_id": str(uuid4()),
        "source_id": str(uuid4()),
        "title": "[测试替身] 示例实验室发布评测工具",
        "summary": "示例实验室宣布开放评测工具。尚未提供性能数据或使用条款。",
        "url": "https://example.invalid/test-only/evaluation-tool",
        "source_name": "TEST_ONLY official source",
        "source_kind": "official",
        "published_at": None,
        "is_demo": False,
    }


@pytest.fixture
def analysis_output(article_data):
    """A hand-authored TEST STUB, never a real model result or factual news."""
    return AnalysisOutput(
        summary=article_data["summary"],
        summary_kind="official_statement",
        entities=[
            {"name": "示例实验室（测试替身）", "entity_type": "organization"},
            {"name": "评测工具（测试替身）", "entity_type": "product"},
        ],
        changes=[
            {
                "description": article_data["summary"],
                "kind": "official_statement",
                "evidence_indices": [0],
            }
        ],
        evidence=[
            {
                "quote": article_data["summary"],
                "url": article_data["url"],
                "kind": "official_statement",
            }
        ],
        impacts=[
            {
                "target": "开发者评测流程",
                "description": "若工具有效，可能降低重复搭建评测流程的成本。",
                "kind": "inference",
                "direction": "positive",
                "evidence_indices": [0],
            }
        ],
        uncertainties=["仅有标题和摘要，缺少性能数据、条款与独立验证；这是测试替身。"],
    )


@pytest.fixture
def model_response():
    """Build TEST-ONLY ID evidence from the actual call source, not fixture UUIDs."""

    def build(source: dict, output: AnalysisOutput | dict) -> str:
        payload = output.model_dump(mode="json") if isinstance(output, AnalysisOutput) else deepcopy(output)
        candidates = evidence_candidates(source)
        references = []
        for evidence in payload["evidence"]:
            matches = [
                candidate for candidate in candidates
                if candidate["text"] == evidence["quote"] and candidate["url"] == evidence["url"]
            ]
            assert matches, "TEST model evidence must match a server candidate from this call's source"
            references.append({"evidence_id": matches[0]["evidence_id"]})
        # Do not validate/rebuild the rest: negative tests deliberately mutate it.
        payload["evidence"] = references
        return json.dumps(payload, ensure_ascii=False)

    return build


@pytest.fixture(scope="session")
def pg_engine():
    raw_url = os.environ.get("TEST_DATABASE_URL")
    if not raw_url:
        pytest.skip("TEST_DATABASE_URL is not set; real PostgreSQL integration tests explicitly skipped")
    try:
        url = make_url(raw_url)
    except Exception:
        pytest.fail("TEST_DATABASE_URL is not a valid SQLAlchemy URL", pytrace=False)
    if url.drivername != "postgresql+psycopg":
        pytest.fail("TEST_DATABASE_URL must use PostgreSQL with psycopg; SQLite is forbidden", pytrace=False)
    if {key.lower() for key in url.query} & {"dbname", "database", "service", "servicefile", "options"}:
        pytest.fail(
            "TEST_DATABASE_URL must not override the database or search path via connection options",
            pytrace=False,
        )
    # Conservative guard: require an explicit test name and never connect to the app database name.
    if not re.search(r"(^|[_-])test([_-]|$)", url.database or "", flags=re.IGNORECASE):
        pytest.fail(
            "TEST_DATABASE_URL must name a dedicated database with a 'test' name component", pytrace=False
        )
    application_url = make_url(Settings(llm_provider="disabled").database_url)
    if url.database == application_url.database or url.database in {"postgres", "template0", "template1"}:
        pytest.fail("Refusing to connect tests to an application or system database", pytrace=False)
    engine = create_engine(url, poolclass=NullPool, connect_args={"connect_timeout": 5})
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def db_session(pg_engine):
    # Migrations belong to the caller. Never create_all/drop_all, truncate, or delete existing rows.
    with pg_engine.connect() as connection:
        transaction = connection.begin()
        try:
            assert connection.scalar(text("SELECT current_database()")) == pg_engine.url.database
            required = set(database.Base.metadata.tables)
            missing = required - set(inspect(connection).get_table_names())
            if missing:
                pytest.fail(
                    "Dedicated PostgreSQL test database is not migrated; missing: "
                    + ", ".join(sorted(missing))
                )
            with Session(
                bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
            ) as session:
                yield session
            assert transaction.is_active, "Application code unexpectedly ended the outer test transaction"
        finally:
            transaction.rollback()


@pytest.fixture
def api_app(settings, monkeypatch):
    # Patch before main's first import, since CORS/logging read settings at module import time.
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    main = importlib.import_module("app.main")
    api = importlib.import_module("app.api")
    forecast_api = importlib.import_module("app.forecast_api")
    monkeypatch.setattr(api, "get_settings", lambda: settings)
    monkeypatch.setattr(forecast_api, "get_settings", lambda: settings)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(database, "get_settings", lambda: settings)

    def no_application_database():
        raise AssertionError("Application DB access is forbidden; use the dedicated test engine")

    monkeypatch.setattr(database, "get_engine", no_application_database)
    monkeypatch.setattr(main, "get_engine", no_application_database)
    monkeypatch.setattr(database, "get_session_factory", no_application_database)
    return main.app


@pytest.fixture
def client(api_app, db_session, pg_engine, monkeypatch, settings):
    main = importlib.import_module("app.main")
    monkeypatch.setattr(main, "get_engine", lambda: pg_engine)
    monkeypatch.setattr(database, "get_engine", lambda: pg_engine)

    def override_get_db():
        yield db_session

    previous_overrides = api_app.dependency_overrides.copy()
    api_app.dependency_overrides[database.get_db] = override_get_db
    try:
        with TestClient(api_app) as test_client:
            test_client.auth = (
                settings.demo_access_username,
                settings.demo_access_password.get_secret_value(),
            )
            yield test_client
    finally:
        api_app.dependency_overrides.clear()
        api_app.dependency_overrides.update(previous_overrides)


@pytest.fixture
def source(db_session):
    item = Source(
        name=f"TEST_ONLY official source {uuid4().hex}",
        adapter_type="rss",
        feed_url="https://openai.com/news/rss.xml",
        website_url="https://example.invalid",
        source_kind="official",
        usage_notes="Hand-authored test fixture; not factual source material.",
        enabled=True,
    )
    db_session.add(item)
    db_session.flush()
    return item


@pytest.fixture
def news(db_session, source, article_data):
    item = NewsItem(
        source=source,
        source_id=source.id,
        external_id=uuid4().hex,
        title=article_data["title"],
        summary=article_data["summary"],
        url=article_data["url"],
        published_at=None,
        domain="ai",
        is_demo=False,
    )
    db_session.add(item)
    db_session.flush()
    return item
