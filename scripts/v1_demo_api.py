"""Private stdin/stdout bridge for the V1 browser acceptance runner."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

TITLE = "[集成测试演示] 曙光实验室更新模型评测平台"
EXCERPT = "虚构测试资料：曙光实验室计划开放自动评测工具、发布社区文档并扩大反馈渠道。尚无实际采用量或收益数据。"
RSS_TITLE = "[集成测试 RSS] 固定对照资讯"


def main_snapshot(url):
    engine = create_engine(url, connect_args={"connect_timeout": 5})
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        migration = conn.scalar(text("SELECT version_num FROM alembic_version"))
        names = list(conn.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")))
        tables = {}
        for name in names:
            assert re.fullmatch(r"[a-z][a-z0-9_]*", name)
            data = list(conn.scalars(text(f'SELECT to_jsonb(record_value)::text FROM "{name}" AS record_value ORDER BY 1')))
            tables[name] = {"rows": len(data), "sha256": hashlib.sha256("\n".join(data).encode()).hexdigest()}
        sources = [{"name": row[0], "status": row[1], "error": (row[2] or "").partition(":")[0] or None}
                   for row in conn.execute(text("SELECT name,last_status,last_error FROM sources ORDER BY name"))]
    engine.dispose()
    with httpx.Client(trust_env=False, timeout=10) as client:
        api = client.get("http://127.0.0.1:8000/api/v1/status")
        front = client.get("http://127.0.0.1:3000/api/v1/status")
        health = client.get("http://127.0.0.1:8000/health")
        frontpage = client.get("http://127.0.0.1:3000/")
        spec = client.get("http://127.0.0.1:8000/openapi.json")
        forbidden_host = client.get("http://127.0.0.1:8000/api/v1/status", headers={"Host": "fixture.invalid"})
        assert forbidden_host.status_code == 400 and forbidden_host.json()["error"]["code"] == "HOST_FORBIDDEN"
        for result in (api, front, health, frontpage, spec):
            result.raise_for_status()
        api_status = api.json()
        contract = spec.json()
        assert api_status == front.json() and api_status["llm"]["zero_call_limit"] is True
        assert api_status["scenario_engine_enabled"] and api_status["forecast_engine_enabled"]
        assert not frontpage.headers.get("www-authenticate") and health.json()["database"] == "ok"
    assert migration, "The running database has no Alembic revision"
    return {"migration": migration, "tables": tables, "sources": sources, "status": api_status,
            "frontend_http": frontpage.status_code, "api_health": health.status_code,
            "loopback_login_challenge": bool(frontpage.headers.get("www-authenticate")), "foreign_host_http": forbidden_host.status_code,
            "openapi_description": contract["info"]["description"], "routes": sorted(contract["paths"])}


def run(root: Path, artifact: Path):
    backend = root / "backend"
    sys.path.insert(0, str(backend))
    from app.config import Settings

    current = Settings()
    url = make_url(current.database_url)
    assert (url.host, url.port, url.database, current.llm_max_calls) == ("127.0.0.1", 55432, "futurelens", 0)
    before = main_snapshot(url)
    (artifact / "main-before.json").write_text(json.dumps(before, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.audit_only:
        print(json.dumps({"migration": before["migration"], "counts": {name: value["rows"] for name, value in before["tables"].items()},
                          "providers": before["status"]["llm"], "openapi_description": before["openapi_description"], "sources": before["sources"]}, ensure_ascii=False))
        return

    schema = "v1_accept_" + uuid4().hex[:12]
    base_test_url = url.set(database="futurelens_test")
    assert not base_test_url.query
    with create_engine(base_test_url).begin() as conn:
        assert conn.scalar(text("SELECT current_database()")) == "futurelens_test"
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    test_url = base_test_url.update_query_dict({"options": f"-csearch_path={schema}"})
    os.environ.update(DATABASE_URL=test_url.render_as_string(hide_password=False), FUTURELENS_LOCAL_DEV="1",
                      LLM_PROVIDER="disabled", LLM_MAX_CALLS="0", QODER_ACCESS_TOKEN="", LLM_API_KEY="", ALLOW_DEMO="true")
    for commands in (("upgrade", "head"), ("check",)):
        subprocess.run([sys.executable, "-B", "-m", "alembic", *commands], cwd=backend, stdout=sys.stderr, check=True)

    from fastapi.testclient import TestClient

    from app import forecast_api, seed
    from app.adapters.sources import GitHubReleaseAdapter, GovUKSearchAdapter, RSSAdapter
    from app.config import get_settings
    from app.database import get_engine, session_scope
    from app.evidence import evidence_candidates, resolve_model_output
    from app.main import app
    from app.services import forecast_datasets, forecasts, ingestion
    from app.services.analysis import source_snapshot

    assert get_settings().llm_provider == "disabled" and get_settings().llm_max_calls == 0
    assert get_engine().url.database == "futurelens_test"
    with get_engine().connect() as conn:
        assert conn.scalar(text("SELECT current_schema()")) == schema
    with session_scope() as db:
        seed.seed_sources(db)

    original_persist = seed.persist_event
    simulation_time = datetime.now(timezone.utc)

    def now():
        return simulation_time

    for module in (forecast_api, forecast_datasets, forecasts):
        module.utcnow = now

    def mock_feed(req):
        if req.url.host == "huggingface.co":
            raise httpx.ReadTimeout("fixed integration timeout", request=req)
        if req.url.host == "api.github.com":
            return httpx.Response(200, json=[])
        if req.url.host == "www.gov.uk":
            return httpx.Response(200, json={"results": []})
        assert req.url.host == "openai.com"
        return httpx.Response(200, text=f"""<?xml version="1.0" encoding="utf-8"?>
        <rss version="2.0"><channel><title>TEST ONLY</title><item><title>{RSS_TITLE}</title>
        <guid>v1-integration-rrss</guid><link>https://example.invalid/v1-integration/fixture-rss</link>
        <description>本条仅验证某个订阅源超时不影响对照源。</description></item></channel></rss>""")

    def no_network(*args, **kwargs):
        raise AssertionError("External HTTP is disabled in the integration process")

    # The app still uses the real feed parser, ingestion service, limiter, route, and database.
    httpx.HTTPTransport.handle_request = no_network
    httpx.AsyncHTTPTransport.handle_async_request = no_network
    transport = httpx.Client(transport=httpx.MockTransport(mock_feed))
    def mock_adapter(adapter_type, settings):
        adapter = {"govuk_search": GovUKSearchAdapter, "github_releases": GitHubReleaseAdapter}.get(adapter_type, RSSAdapter)
        return adapter(settings, transport)

    ingestion.get_source_adapter = mock_adapter

    def demo_fixture(db, news, _original, **kwargs):
        assert kwargs == {"provider": None, "model_name": None, "demo": True}
        news.title = TITLE
        news.summary = EXCERPT
        article = source_snapshot(news)
        original = next(item for item in evidence_candidates(article) if item["field"] == "summary")
        a, b = "曙光评测工具（测试）", "曙光实验室（测试）"
        paths = [
            (a, "工具复用路径", [0], []), (b, "重复评测搭建减少", [], [0]),
            (a, "文档可独立阅读", [1], []), (b, "学习成本可能变化", [], [0, 2]),
            (b, "反馈渠道可能收到更多意见", [2], []),
        ]
        payload = {
            "summary": EXCERPT, "summary_kind": "assumption", "uncertainties": ["明确标记的固定集成测试资料。"],
            "entities": [{"name": a, "entity_type": "product"}, {"name": b, "entity_type": "organization"}],
            "changes": [{"description": item, "kind": "assumption", "evidence_indices": [0]}
                        for item in ("计划开放自动评测工具", "计划发布社区文档", "计划扩大反馈渠道")],
            "evidence": [{"evidence_id": original["evidence_id"]}],
            "impacts": [{"target": target, "description": desc, "kind": "inference", "direction": "unknown", "evidence_indices": [0]}
                        for target, desc, _, _ in paths],
            "impact_paths": [{"change_indices": changes, "parent_indices": parents, "reasoning": "按虚构资料中的路径依赖推断。",
                              "uncertainties": ["仅用于集成演示。"]} for _, _, changes, parents in paths],
        }
        # Exercise the normal grounding rules with an official-source negative control.
        attributed_article = {**article, "source_kind": "official"}
        official = resolve_model_output(json.dumps({**payload, "summary_kind": "official_statement"}), attributed_article)
        assert official.summary_kind == "official_statement"
        invalid = {**payload, "summary_kind": "fact"}
        from app.errors import AppError
        try:
            resolve_model_output(json.dumps(invalid), attributed_article)
        except AppError as error:
            assert error.code == "ANALYSIS_UNVERIFIED_FACT"
        else:
            raise AssertionError("Official attribution improperly passed as a verified fact")
        return original_persist(db, news, resolve_model_output(json.dumps(payload), article), **kwargs)

    seed.persist_event = demo_fixture

    def output(value):
        print(json.dumps(value, ensure_ascii=True), flush=True)

    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 40000), raise_server_exceptions=True) as client:
        output({"ready": True, "database": "futurelens_test", "schema": schema, "simulation_base": simulation_time.isoformat()})
        for line in sys.stdin:
            request = json.loads(line)
            if request["action"] == "clock":
                value = datetime.fromisoformat(request["value"])
                assert value.tzinfo is not None
                simulation_time = value
                output({"clock": value.isoformat()})
            elif request["action"] == "api":
                target = request["path"]
                assert target.startswith(("/api/v1/", "/openapi.json")) and not target.startswith("//")
                response = client.request(request["method"], target, headers=request.get("headers"), content=request.get("body"))
                output({"status": response.status_code, "headers": dict(response.headers), "body": response.text})
            elif request["action"] == "verify":
                with get_engine().connect() as conn:
                    names = list(conn.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname=current_schema() ORDER BY tablename")))
                    for name in names:
                        assert re.fullmatch(r"[a-z][a-z0-9_]*", name)
                    counts = {name: conn.scalar(text(f'SELECT count(*) FROM "{name}"')) for name in names}
                assert counts["model_calls"] == 0
                # Use an explicit loopback-only client after restoring the baseline HTTP method.
                httpx.HTTPTransport.handle_request = original_http_send
                after = main_snapshot(url)
                assert after["tables"] == before["tables"] and after["migration"] == before["migration"]
                (artifact / "main-after.json").write_text(json.dumps(after, ensure_ascii=False, indent=2), encoding="utf-8")
                output({"counts": counts, "main_rows_match": True})
                break
    transport.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--audit-only", action="store_true")
    args = parser.parse_args()
    args.artifact.mkdir(parents=True, exist_ok=True)
    original_http_send = httpx.HTTPTransport.handle_request
    run(args.root, args.artifact)
