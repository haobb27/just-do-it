"""Milestone B3 tests: BYOK Multi-Model Routing, Selective Auto-Analyze, Forecast Draft Suggester, Outcome Check Assistant & Retrospectives."""
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import pytest
from review_helpers import approve_paths
from sqlalchemy import select

from app.adapters.llm import OpenAICompatibleAdapter
from app.errors import AppError
from app.models import Event, Forecast, ImpactRelation, ModelCall, NewsItem, Source
from app.schemas import AnalysisOutput
from app.services.analysis import persist_event
from app.services.forecast_suggester import (
    ForecastSuggestAdapter,
    ForecastSuggestRequest,
    suggest_forecast_drafts,
)
from app.services.llm_byok import (
    LLMConnectionTestRequest,
    auto_analyze_high_signal_news,
    build_byok_settings,
    check_llm_connection,
    validate_byok_base_url,
)


def _create_official_source(db_session, *, name="OpenAI B3 Official", website="https://openai.com"):
    src = Source(
        name=name,
        adapter_type="rss",
        feed_url=f"{website}/news/rss.xml",
        website_url=website,
        source_kind="official",
        usage_notes="B3 test official source",
        enabled=True,
    )
    db_session.add(src)
    db_session.flush()
    return src


def _create_real_event(db_session, source, analysis_output, *, title, summary, url):
    news = NewsItem(
        source=source,
        source_id=source.id,
        external_id=uuid4().hex,
        title=title,
        summary=summary,
        url=url,
        published_at=datetime.now(timezone.utc) - timedelta(days=2),
        domain="ai",
        is_demo=False,
    )
    db_session.add(news)
    db_session.flush()
    payload = analysis_output.model_dump(mode="json")
    payload.update(
        summary=summary,
        summary_kind="inference",
        entities=[{"name": "OpenAI", "entity_type": "company"}],
        evidence=[{"quote": summary, "url": url, "kind": "official_statement"}],
        changes=[{"description": summary, "kind": "inference", "evidence_indices": [0]}],
        impacts=[{
            "target": "OpenAI",
            "description": "OpenAI 将在未来 30 天内公布后量子迁移技术文档。",
            "kind": "inference",
            "direction": "positive",
            "evidence_indices": [0],
        }],
        impact_paths=[{
            "change_indices": [0],
            "parent_indices": [],
            "reasoning": "联合声明发布后需给出客户迁移路线图。",
            "uncertainties": ["若标准机构延期则公告节奏推迟。"],
        }],
        verification_questions=["未来 30 天内 OpenAI 官网是否发布至少 1 篇后量子密码迁移技术指南？"],
    )
    snap = {
        "news_item_id": str(news.id),
        "source_id": str(source.id),
        "title": news.title,
        "summary": news.summary,
        "url": news.url,
        "source_name": source.name,
        "source_kind": "official",
        "published_at": news.published_at.isoformat(),
        "is_demo": False,
    }
    return persist_event(
        db_session, news, AnalysisOutput.model_validate(payload), provider=None, model_name="TEST_B3", snapshot=snap
    )


def test_byok_presets_ssrf_validation_connection_test_and_auto_analyze(client, db_session, settings, analysis_output, model_response):
    # 1. Presets endpoint returns curated models without any key
    presets = client.get("/api/v1/llm/presets").json()
    assert len(presets["presets"]) >= 5
    assert "X-LLM-API-Key" in presets["byok_headers"]
    assert all("api_key" not in p for p in presets["presets"])

    # 2. SSRF & URL validation rules
    assert validate_byok_base_url("https://api.deepseek.com/v1") == ("https://api.deepseek.com/v1", False)
    assert validate_byok_base_url("http://127.0.0.1:11434/v1") == ("http://127.0.0.1:11434/v1", True)
    for bad_url in (
        "http://api.deepseek.com/v1",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.1/v1",
        "https://user:pass@api.deepseek.com/v1",
        "https://metadata.google.internal/v1",
    ):
        with pytest.raises(AppError):
            validate_byok_base_url(bad_url)

    # Local Ollama allows empty api_key; remote HTTPS requires api_key
    local_cfg = build_byok_settings(settings, base_url="http://127.0.0.1:11434/v1", model="qwen2.5:14b", api_key="")
    assert local_cfg.llm_provider == "openai-compatible" and local_cfg.llm_model == "qwen2.5:14b"
    with pytest.raises(AppError):
        build_byok_settings(settings, base_url="https://api.deepseek.com/v1", model="deepseek-chat", api_key="")

    # 3. Connection test (200 ok + 401 auth failure without leaking key)
    def ok_handler(request: httpx.Request):
        assert request.headers.get("Authorization") == "Bearer sk-user-secret-test"
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": true}'}}], "usage": {"total_tokens": 12}})

    ok_res = check_llm_connection(
        settings,
        LLMConnectionTestRequest(base_url="https://api.deepseek.com/v1", model="deepseek-chat", api_key="sk-user-secret-test"),
        client=httpx.Client(transport=httpx.MockTransport(ok_handler)),
    )
    assert ok_res["ok"] is True
    assert "sk-user-secret-test" not in json.dumps(ok_res)

    fail_res = check_llm_connection(
        settings,
        LLMConnectionTestRequest(base_url="https://api.deepseek.com/v1", model="deepseek-chat", api_key="sk-bad-key"),
        client=httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(401))),
    )
    assert fail_res["ok"] is False and fail_res["error_code"] == "LLM_AUTH_FAILED"
    assert "sk-bad-key" not in json.dumps(fail_res)

    # 4. Selective high-signal auto-analyze: prioritizes official/aihot, skips noisy github_releases and short summaries
    s_official = _create_official_source(db_session)
    s_gh = Source(
        name="Noisy GitHub Releases", adapter_type="github_releases", feed_url="https://api.github.com/repos/a/b/releases",
        website_url="https://github.com/a/b", source_kind="official", usage_notes="noisy", enabled=True,
    )
    db_session.add(s_gh)
    db_session.flush()

    n_good = NewsItem(
        source_id=s_official.id, external_id=uuid4().hex,
        title="OpenAI releases formal post-quantum migration blueprint",
        summary="OpenAI published a detailed technical roadmap for migrating production TLS and API keys to NIST post-quantum algorithms.",
        url="https://openai.com/index/pqc-blueprint", published_at=datetime.now(timezone.utc), domain="ai",
    )
    n_short = NewsItem(
        source_id=s_official.id, external_id=uuid4().hex, title="Short note", summary="Too short",
        url="https://openai.com/index/short", published_at=datetime.now(timezone.utc), domain="ai",
    )
    n_noisy = NewsItem(
        source_id=s_gh.id, external_id=uuid4().hex, title="SDK v1.0.2",
        summary="Routine patch release metadata with minor dependency bump across internal helper modules.",
        url="https://github.com/a/b/releases/tag/v1.0.2", published_at=datetime.now(timezone.utc), domain="ai",
    )
    db_session.add_all([n_good, n_short, n_noisy])
    db_session.commit()

    dry = client.post("/api/v1/news/auto-analyze", json={"max_items": 3, "dry_run": True}).json()
    assert dry["selected"] == 1
    assert dry["candidates"][0]["news_id"] == str(n_good.id)

    # Real batch run with BYOK settings and mocked OpenAICompatibleAdapter
    byok_cfg = build_byok_settings(settings, base_url="https://api.deepseek.com/v1", model="deepseek-chat", api_key="sk-batch-test")

    def batch_handler(request: httpx.Request):
        req_body = json.loads(request.content)
        src = json.loads(req_body["messages"][1]["content"])
        custom_out = analysis_output.model_dump(mode="json")
        custom_out.update(
            summary=n_good.summary,
            summary_kind="inference",
            evidence=[{"quote": n_good.summary, "url": n_good.url, "kind": "official_statement"}],
            changes=[{"description": n_good.summary, "kind": "inference", "evidence_indices": [0]}],
            impacts=[{
                "target": "云基础设施团队",
                "description": "需要评估后量子迁移节奏。",
                "kind": "inference",
                "direction": "mixed",
                "evidence_indices": [0],
            }],
        )
        content = model_response(src, custom_out)
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": content}}]})

    batch_res = auto_analyze_high_signal_news(
        db_session,
        byok_cfg,
        max_items=3,
        request_id="req-b3-batch",
        adapter_factory=lambda cfg: OpenAICompatibleAdapter(cfg, client=httpx.Client(transport=httpx.MockTransport(batch_handler))),
    )
    assert batch_res["selected"] == 1
    assert batch_res["analyzed"] == 1
    assert batch_res["failed"] == 0
    assert db_session.get(Event, UUID(batch_res["results"][0]["event_id"])) is not None


def test_forecast_draft_suggester_persists_drafts_preserving_m2_gate(client, db_session, llm_settings, analysis_output):
    src = _create_official_source(db_session)
    ev = _create_real_event(
        db_session, src, analysis_output,
        title="OpenAI 与 Anthropic 发布后量子密码迁移联合声明",
        summary="OpenAI 与 Anthropic 宣布推动互联网向 NIST 后量子密码标准迁移并配合政府披露。",
        url="https://openai.com/index/pqc-joint",
    )
    db_session.commit()
    impact_id = db_session.scalar(select(ImpactRelation.id).where(ImpactRelation.event_id == ev.id))

    mock_payload = {
        "choices": [{
            "finish_reason": "stop",
            "message": {
                "content": json.dumps({
                    "suggestions": [
                        {
                            "impact_id": str(impact_id),
                            "source_id": str(src.id),
                            "metric": "OpenAI 官方发布后量子密码迁移技术文档或公告篇数",
                            "unit": "篇",
                            "threshold": "1",
                            "window_days": 30,
                            "rationale": "检验联合声明是否转化为面向开发者的可落地迁移技术文档。",
                            "falsification_note": "若 30 天内无任何技术文档发布，说明短期仍停留在原则性倡议阶段。",
                        }
                    ]
                }, ensure_ascii=False)
            },
        }],
        "usage": {"prompt_tokens": 700, "completion_tokens": 220, "total_tokens": 920},
    }
    adapter = ForecastSuggestAdapter(
        llm_settings,
        client=httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=mock_payload))),
    )

    res = suggest_forecast_drafts(
        db_session,
        ev,
        ForecastSuggestRequest(max_suggestions=2, save_as_drafts=True),
        llm_settings,
        adapter=adapter,
        request_id="req-b3-suggest-1",
    )
    assert res["suggestions_count"] == 1
    assert res["saved_count"] == 1
    draft_id = res["suggestions"][0]["draft_id"]
    assert draft_id is not None

    draft = db_session.get(Forecast, UUID(draft_id))
    assert draft is not None and draft.status == "draft"

    # Audit row recorded
    call = db_session.scalar(select(ModelCall).where(ModelCall.request_id == "req-b3-suggest-1"))
    assert call is not None and call.status == "succeeded" and call.usage["total_tokens"] == 920

    # Strict M2 human review gate is NEVER bypassed: submit -> publish BEFORE M2 review MUST fail!
    sub = client.post(f"/api/v1/events/{ev.id}/forecasts/{draft_id}/workflow/submit")
    assert sub.status_code == 200 and sub.json()["status"] == "pending_review"
    pub = client.post(f"/api/v1/events/{ev.id}/forecasts/{draft_id}/workflow/publish")
    assert pub.status_code == 422


def test_outcome_verification_assistant_and_error_retrospective_loop(client, db_session, analysis_output):
    src = _create_official_source(db_session, name="OpenAI Verification Official", website="https://openai.com")
    ev = _create_real_event(
        db_session, src, analysis_output,
        title="OpenAI 宣布后量子迁移路线",
        summary="OpenAI 宣布加速后量子密码迁移并将在官网发布迁移技术公告。",
        url="https://openai.com/index/pqc-roadmap",
    )
    db_session.commit()
    impact_id = db_session.scalar(select(ImpactRelation.id).where(ImpactRelation.event_id == ev.id))

    # Approve M2 path and publish a real baseline forecast
    approve_paths(client, f"/api/v1/events/{ev.id}")
    created = client.post(
        f"/api/v1/events/{ev.id}/forecasts",
        json={
            "impact_id": str(impact_id),
            "source_id": str(src.id),
            "rule": {"metric": "OpenAI 后量子迁移公告篇数", "unit": "篇", "threshold": "1", "window_days": 14},
        },
    )
    assert created.status_code == 201, created.text
    forecast_id = UUID(created.json()["id"])

    # Calling retrospective BEFORE resolution fails with 409
    early_retro = client.post(
        f"/api/v1/forecasts/{forecast_id}/retrospectives",
        json={
            "reviewer": "复盘员",
            "error_category": "accurate",
            "root_cause": "测试未结算拦截",
            "lesson_learned": "测试未结算拦截",
        },
    )
    assert early_retro.status_code == 409

    # Move the forecast window into the past to simulate deadline reached cleanly
    past_start = datetime.now(timezone.utc) - timedelta(days=20)
    past_end = datetime.now(timezone.utc) - timedelta(days=6)
    fc = db_session.get(Forecast, forecast_id)
    fc.horizon_start = past_start
    fc.horizon_end = past_end
    defn = dict(fc.definition)
    defn["horizon_start"] = past_start.isoformat()
    defn["deadline"] = past_end.isoformat()
    fc.definition = defn

    # Seed 2 matching official announcements inside [past_start, past_end]
    db_session.add_all([
        NewsItem(
            source_id=src.id, external_id=uuid4().hex,
            title="OpenAI 发布后量子迁移技术指南与时间表公告",
            summary="OpenAI 正式公布企业 API 与 TLS 后量子迁移分阶段实施方案。",
            url="https://openai.com/index/pqc-guide-1",
            published_at=past_start + timedelta(days=3),
            domain="ai",
        ),
        NewsItem(
            source_id=src.id, external_id=uuid4().hex,
            title="OpenAI 后量子迁移开发者测试端点上线公告",
            summary="开发者现可在测试环境验证后量子混合密钥交换兼容性。",
            url="https://openai.com/index/pqc-guide-2",
            published_at=past_start + timedelta(days=8),
            domain="ai",
        ),
    ])
    db_session.commit()

    # 1. Run Outcome Verification Assistant
    check = client.post(f"/api/v1/forecasts/{forecast_id}/check-outcome")
    assert check.status_code == 200, check.text
    check_data = check.json()
    assert check_data["is_due"] is True
    assert check_data["matched_count"] == 2
    assert check_data["suggested_outcome"] == "occurred"
    assert len(check_data["suggested_review_payload"]["reports"]) == 2

    # 2. 1-click human confirmation using the assistant's suggested_review_payload
    review_body = dict(check_data["suggested_review_payload"], reviewer="人类核验员")
    settled = client.post(f"/api/v1/events/{ev.id}/forecasts/{forecast_id}/reviews", json=review_body)
    assert settled.status_code == 201, settled.text
    assert settled.json()["status"] == "resolved"
    assert settled.json()["reviews"][0]["outcome"] == "occurred"

    # 3. Record post-resolution error retrospective & verify list + category summary
    retro = client.post(
        f"/api/v1/forecasts/{forecast_id}/retrospectives",
        json={
            "reviewer": "复盘分析员",
            "error_category": "accurate",
            "root_cause": "九家厂商联合背书叠加 NIST 标准落地，驱动 OpenAI 在两周内发布两篇官方迁移指南，因果传导路径与时间窗口判断准确。",
            "lesson_learned": "大厂联合安全声明后的 14-30 天内，官方技术落地文档的命中率较高，可继续作为可验证代理指标。",
        },
    )
    assert retro.status_code == 201, retro.text
    retro_data = retro.json()
    assert retro_data["outcome"] == "occurred"
    assert retro_data["error_category"] == "accurate"

    listed = client.get(f"/api/v1/forecasts/retrospectives?forecast_id={forecast_id}").json()
    assert listed["total"] == 1
    assert listed["summary"]["by_error_category"]["accurate"] == 1


def test_team_passcode_setup_verify_change_and_review_gate(client, tmp_path, settings, monkeypatch):
    key_file = tmp_path / "team_admin.json"
    cfg = settings.model_copy(update={"team_key_file": key_file})
    monkeypatch.setattr("app.api.get_settings", lambda: cfg)
    monkeypatch.setattr("app.forecast_api.get_settings", lambda: cfg)

    assert client.get("/api/v1/team/status").json() == {"configured": False, "unlocked": False}
    setup = client.post("/api/v1/team/setup", json={"key": "initpass99"})
    assert setup.status_code == 200 and setup.json()["configured"] is True

    # Without X-Team-Key, internal review queue returns 401
    assert client.get("/api/v1/review-queue").status_code == 401
    assert client.post("/api/v1/team/verify", json={"key": "wrong-pass"}).status_code == 401
    assert client.post("/api/v1/team/verify", json={"key": "initpass99"}).status_code == 200
    assert client.get("/api/v1/review-queue", headers={"X-Team-Key": "initpass99"}).status_code == 200

    # Change passcode cleanly
    chg = client.post("/api/v1/team/change-key", json={"old_key": "initpass99", "new_key": "nextpass88"})
    assert chg.status_code == 200 and chg.json()["changed"] is True
    assert client.get("/api/v1/review-queue", headers={"X-Team-Key": "initpass99"}).status_code == 401
    assert client.get("/api/v1/review-queue", headers={"X-Team-Key": "nextpass88"}).status_code == 200
