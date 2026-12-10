"""Tests for v3.3 Quant Signal Radar & Zero-Look-Ahead Event-Driven Backtest Engine."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import uuid4

import httpx

from app.models import NewsItem, PredictionCheck
from app.schemas import AnalysisOutput
from app.services.analysis import persist_event
from app.services.quant_engine import (
    QuantBacktestRequest,
    build_quant_radar,
    fetch_yahoo_history,
    run_quant_backtest,
)


def _mock_yahoo_client(series_by_ticker: dict[str, list[tuple[str, float]]]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        # URL: .../v8/finance/chart/{SYM}?range=...
        sym = request.url.path.rsplit("/", 1)[-1].upper()
        bars = series_by_ticker.get(sym)
        if not bars:
            return httpx.Response(404, json={"chart": {"result": None}})
        timestamps = [
            int(datetime.fromisoformat(d).replace(tzinfo=timezone.utc).timestamp()) + 16 * 3600
            for d, _ in bars
        ]
        closes = [c for _, c in bars]
        payload = {
            "chart": {
                "result": [
                    {
                        "meta": {
                            "currency": "USD",
                            "regularMarketPrice": closes[-1],
                            "chartPreviousClose": closes[0],
                        },
                        "timestamp": timestamps,
                        "indicators": {"quote": [{"close": closes}]},
                    }
                ]
            }
        }
        return httpx.Response(200, content=json.dumps(payload).encode("utf-8"))

    return httpx.Client(transport=httpx.MockTransport(handler))


def _seed_event_with_check(
    db_session,
    source,
    analysis_output,
    *,
    title: str,
    target: str,
    direction: str,
    probability: int,
    depth_layer: int,
    ticker: str,
    created_at: datetime,
    domain: str = "ai",
):
    news = NewsItem(
        source=source,
        source_id=source.id,
        external_id=uuid4().hex,
        title=title,
        summary=f"{title} — detailed factual summary for testing.",
        url=f"https://example.invalid/{uuid4().hex}",
        published_at=created_at,
        domain=domain,
    )
    db_session.add(news)
    db_session.flush()

    payload = analysis_output.model_dump(mode="json")
    payload.update(
        summary=news.summary,
        summary_kind="inference",
        evidence=[{"quote": news.summary, "url": news.url, "kind": "official_statement"}],
        changes=[{"description": news.summary, "kind": "inference", "evidence_indices": [0]}],
        entities=[{"name": target, "entity_type": "company"}],
        impacts=[
            {
                "target": target,
                "description": f"{target} impact test",
                "kind": "inference",
                "direction": direction,
                "evidence_indices": [0],
            }
        ],
    )
    ev = persist_event(
        db_session,
        news,
        AnalysisOutput.model_validate(payload),
        provider=None,
        model_name="TEST_QUANT",
    )
    ev.created_at = created_at
    db_session.flush()

    rec = PredictionCheck(
        event_id=ev.id,
        impact_id=None,
        event_title=title,
        target=target,
        prediction_text=f"{target} directional move",
        direction=direction,
        depth_layer=depth_layer,
        predicted_probability=probability,
        mapped_tickers=[{"ticker": ticker, "name_zh": ticker, "sector": "AI 芯片"}],
        baseline_prices={},
        latest_prices={},
        check_interval_days=3,
        next_check_at=created_at,
        check_count=0,
        status="tracking",
        matched_evidence=[],
        created_at=created_at,
    )
    db_session.add(rec)
    db_session.commit()
    return ev, rec


def test_fetch_yahoo_history_parses_daily_bars():
    client = _mock_yahoo_client(
        {
            "NVDA": [
                ("2026-12-01", 100.0),
                ("2026-12-02", 105.0),
                ("2026-12-03", 110.0),
            ]
        }
    )
    res = fetch_yahoo_history("NVDA", client=client)
    assert res is not None
    assert res["ticker"] == "NVDA"
    assert res["price"] == 110.0
    assert len(res["bars"]) == 3
    assert res["change_1d_pct"] == 4.76
    assert res["sparkline"] == [100.0, 105.0, 110.0]


def test_backtest_zero_lookahead_long_short_fees_and_pending(db_session, source, analysis_output):
    # Signal 1: Long NVDA on Dec 2 (high prob 74%) -> enters Dec 2 ($100), exits T+2 Dec 4 ($110) => +10.0% - 0.1% fee = +9.9%
    _seed_event_with_check(
        db_session,
        source,
        analysis_output,
        title="NVIDIA Blackwell ramp accelerates",
        target="NVIDIA",
        direction="positive",
        probability=74,
        depth_layer=1,
        ticker="NVDA",
        created_at=datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc),
    )
    # Signal 2: Short USO on Dec 3 (mid prob 62%) -> enters Dec 3 ($80), exits T+2 Dec 5 ($76) => +5.0% - 0.1% fee = +4.9%
    _seed_event_with_check(
        db_session,
        source,
        analysis_output,
        title="OPEC signals output increase",
        target="Crude Oil",
        direction="negative",
        probability=62,
        depth_layer=2,
        ticker="USO",
        created_at=datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc),
        domain="energy_climate",
    )
    # Signal 3: Event on Dec 9 AFTER latest market bar Dec 5 -> MUST be pending_market (no fake return!)
    _seed_event_with_check(
        db_session,
        source,
        analysis_output,
        title="Fresh NVDA announcement today",
        target="NVIDIA",
        direction="positive",
        probability=72,
        depth_layer=1,
        ticker="NVDA",
        created_at=datetime(2026, 12, 9, 8, 0, tzinfo=timezone.utc),
    )

    mock_client = _mock_yahoo_client(
        {
            "NVDA": [
                ("2026-12-01", 90.0),  # Prior bar MUST NOT be used for Dec 2 signal!
                ("2026-12-02", 100.0),
                ("2026-12-03", 104.0),
                ("2026-12-04", 110.0),
                ("2026-12-05", 112.0),
            ],
            "USO": [
                ("2026-12-02", 82.0),
                ("2026-12-03", 80.0),
                ("2026-12-04", 78.0),
                ("2026-12-05", 76.0),
            ],
            "SPY": [
                ("2026-12-01", 500.0),
                ("2026-12-02", 500.0),
                ("2026-12-03", 505.0),
                ("2026-12-04", 510.0),  # +2.0% from Dec 2
                ("2026-12-05", 510.0),  # +0.99% from Dec 3
            ],
        }
    )

    result = run_quant_backtest(
        db_session,
        QuantBacktestRequest(
            days=365,
            domain="all",
            min_probability=50,
            max_depth=3,
            holding_days=2,
            allow_short=True,
            fee_bps=10.0,
        ),
        client=mock_client,
    )

    summary = result["summary"]
    assert summary["total_signals"] == 3
    assert summary["settled_trades"] == 2
    assert summary["pending_trades"] == 1
    assert summary["win_rate_pct"] == 100.0

    by_title = {t["event_title"]: t for t in result["trades"]}
    nvda_tr = by_title["NVIDIA Blackwell ramp accelerates"]
    assert nvda_tr["entry_date"] == "2026-12-02"
    assert nvda_tr["entry_price"] == 100.0  # Strictly zero look-ahead (NOT 90.0 from Dec 1)
    assert nvda_tr["exit_date"] == "2026-12-04"
    assert nvda_tr["net_return_pct"] == 9.9
    assert nvda_tr["benchmark_pct"] == 2.0
    assert nvda_tr["alpha_pct"] == 7.9

    uso_tr = by_title["OPEC signals output increase"]
    assert uso_tr["side"] == "short"
    assert uso_tr["net_return_pct"] == 4.9

    fresh_tr = by_title["Fresh NVDA announcement today"]
    assert fresh_tr["status"] == "pending_market"
    assert fresh_tr["net_return_pct"] is None

    # Calibration buckets separated 70%+ vs 60-69%
    buckets = {b["min_prob"]: b for b in result["calibration_buckets"]}
    assert buckets[70]["trade_count"] == 1
    assert buckets[70]["avg_return_pct"] == 9.9
    assert buckets[60]["trade_count"] == 1
    assert buckets[60]["avg_return_pct"] == 4.9

    # Long-only filter excludes short USO trade
    long_only = run_quant_backtest(
        db_session,
        QuantBacktestRequest(days=365, allow_short=False, holding_days=2),
        client=mock_client,
    )
    assert long_only["summary"]["settled_trades"] == 1


def test_quant_radar_and_http_routes(client, db_session, source, analysis_output, monkeypatch):
    _seed_event_with_check(
        db_session,
        source,
        analysis_output,
        title="Microsoft expands Azure AI capacity",
        target="Microsoft",
        direction="positive",
        probability=76,
        depth_layer=1,
        ticker="MSFT",
        created_at=datetime.now(timezone.utc),
    )

    mock_http = _mock_yahoo_client(
        {
            "MSFT": [("2026-12-03", 450.0), ("2026-12-04", 460.0), ("2026-12-05", 470.0)],
            "SPY": [("2026-12-03", 500.0), ("2026-12-04", 502.0), ("2026-12-05", 505.0)],
        }
    )

    radar = build_quant_radar(db_session, days=30, domain="ai", client=mock_http)
    assert radar["summary"]["active_signal_assets"] >= 1
    msft = next(a for a in radar["assets"] if a["ticker"] == "MSFT")
    assert msft["stance"] == "bullish"
    assert msft["net_score"] > 0
    assert msft["price"] == 470.0

    # Verify HTTP API endpoints without live external network
    from app.services import quant_engine

    monkeypatch.setattr(
        quant_engine,
        "_fetch_histories_map",
        lambda tickers, settings=None, range_str="3mo", client=None: {
            "MSFT": fetch_yahoo_history("MSFT", client=mock_http),
            "SPY": fetch_yahoo_history("SPY", client=mock_http),
        },
    )

    r_sig = client.get("/api/v1/quant/signals?days=30")
    assert r_sig.status_code == 200
    assert r_sig.json()["total"] >= 1

    r_radar = client.get("/api/v1/quant/radar?days=30&domain=ai")
    assert r_radar.status_code == 200
    assert any(a["ticker"] == "MSFT" for a in r_radar.json()["assets"])

    r_bt = client.post(
        "/api/v1/quant/backtest",
        json={"days": 30, "domain": "all", "min_probability": 50, "holding_days": 3, "allow_short": True},
    )
    assert r_bt.status_code == 200
    assert "summary" in r_bt.json()
    assert "calibration_buckets" in r_bt.json()


def test_cross_market_tickers_calibration_and_paper_portfolio(db_session, source, analysis_output):
    from app.services.market_anchor import compute_impact_probability, map_text_to_tickers
    from app.services.paper_portfolio import (
        OpenPaperPositionRequest,
        close_paper_position,
        delete_paper_position,
        list_paper_positions,
        open_paper_position,
    )
    from app.services.probability_calibration import build_calibration_profile

    # 1. Cross-market China/HK & semiconductor mapping works cleanly
    cn_hits = map_text_to_tickers("阿里巴巴发布通义千问 Qwen 新模型，DeepSeek 推动中概科技上涨", domain="ai", limit=3)
    cn_tickers = {h["ticker"] for h in cn_hits}
    assert "9988.HK" in cn_tickers
    assert "KWEB" in cn_tickers

    semi_hits = map_text_to_tickers("ASML EUV lithography & Micron HBM supply tightens", domain="ai", limit=3)
    semi_tickers = {h["ticker"] for h in semi_hits}
    assert "ASML" in semi_tickers
    assert "MU" in semi_tickers

    # 2. Empirical Bayes self-calibration adjusts multiplier downward when historical accuracy < predicted
    for i in range(6):
        _, rec = _seed_event_with_check(
            db_session,
            source,
            analysis_output,
            title=f"AI calibration sample #{i}",
            target="NVIDIA",
            direction="positive",
            probability=80,
            depth_layer=1,
            ticker="NVDA",
            created_at=datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc),
        )
        # 2 hits + 4 misses = 33.3% actual vs 80% predicted => should shrink multiplier < 0.95
        rec.status = "verified_hit" if i < 2 else "verified_miss"
    db_session.commit()

    cal = build_calibration_profile(db_session, include_market=False, use_cache=False)
    assert cal["overall"]["status"] == "active"
    assert cal["overall"]["sample_count"] == 6
    assert cal["overall"]["multiplier"] < 0.95

    raw_p, _, _ = compute_impact_probability(depth_layer=1, parent_probability=None, kind="inference", direction="positive")
    cal_p, _, cal_formula = compute_impact_probability(
        depth_layer=1,
        parent_probability=None,
        kind="inference",
        direction="positive",
        calibration_multiplier=cal["overall"]["multiplier"],
        calibration_samples=6,
    )
    assert cal_p < raw_p
    assert "自校准" in cal_formula

    # 3. Paper portfolio open -> live mark-to-market -> close -> delete
    entry_client = _mock_yahoo_client({"9988.HK": [("2026-12-08", 80.0)]})
    opened = open_paper_position(
        db_session,
        OpenPaperPositionRequest(ticker="9988.HK", side="long", notional_usd=10000.0, target_hold_days=3),
        quote_client=entry_client,
    )
    assert opened["ticker"] == "9988.HK"
    assert opened["entry_price"] == 80.0
    assert opened["status"] == "open"

    mtm_client = _mock_yahoo_client({"9988.HK": [("2026-12-09", 88.0)]})
    book = list_paper_positions(db_session, quote_client=mtm_client)
    assert book["summary"]["open_count"] == 1
    assert book["summary"]["unrealized_pnl_usd"] == 1000.0  # +10% on $10,000

    from uuid import UUID

    closed = close_paper_position(db_session, UUID(opened["id"]), quote_client=mtm_client)
    assert closed["status"] == "closed"
    assert closed["pnl_pct"] == 10.0
    assert closed["pnl_usd"] == 1000.0

    deleted = delete_paper_position(db_session, UUID(opened["id"]))
    assert deleted["deleted"] is True


def test_v35_batch_verify_evolution_lessons_local_worker_and_brief(
    client, db_session, source, analysis_output, tmp_path, monkeypatch
):
    from app.config import get_settings
    from app.services import quant_engine
    from app.services.local_worker_llm import (
        LocalWorkerConfigRequest,
        clear_local_worker_config,
        get_local_worker_status,
        resolve_worker_llm_settings,
        save_local_worker_config,
    )
    from app.services.prediction_tracker import collect_evolution_lessons, run_batch_prediction_verification

    # 1. Opt-in local worker config saves to isolated tmp_path, masks key, resolves settings, and clears cleanly
    cfg_path = tmp_path / "llm_worker.json"
    assert get_local_worker_status(cfg_path)["enabled"] is False
    st = save_local_worker_config(
        LocalWorkerConfigRequest(
            enabled=True,
            base_url="https://api.deepseek.com/v1",
            api_key="sk-testsecretkey9988",
            model="deepseek-flash",
            auto_translate=True,
            auto_analyze_top=True,
        ),
        path=cfg_path,
    )
    assert st["enabled"] is True
    assert st["key_masked"] == "sk-***9988"
    assert "testsecret" not in st["key_masked"]
    eff, opts = resolve_worker_llm_settings(get_settings(), path=cfg_path)
    assert eff.llm_model == "deepseek-flash"
    assert opts["using_local_worker"] is True
    cleared = clear_local_worker_config(cfg_path)
    assert cleared["enabled"] is False

    # 2. Batch verification + evolution lessons extraction
    _, rec = _seed_event_with_check(
        db_session,
        source,
        analysis_output,
        title="Oil supply surge lowers crude futures",
        target="Crude Oil",
        direction="negative",
        probability=70,
        depth_layer=1,
        ticker="USO",
        created_at=datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc),
        domain="energy_climate",
    )
    rec.baseline_prices = {"USO": {"price": 80.0, "currency": "USD", "name_zh": "原油 ETF"}}
    db_session.commit()

    quote_http = _mock_yahoo_client({"USO": [("2026-12-08", 74.0)]})
    no_llm_settings = get_settings().model_copy(update={"llm_provider": "none", "llm_base_url": "", "llm_model": ""})
    batch_res = run_batch_prediction_verification(
        db_session,
        no_llm_settings,
        limit=5,
        include_undue=True,
        quote_client=quote_http,
    )
    assert batch_res["verified"] == 1
    assert batch_res["decided"] == 1
    assert batch_res["items"][0]["status"] == "verified_hit"

    lessons = collect_evolution_lessons(db_session, domain="energy_climate", limit=5)
    assert lessons["total"] >= 1
    assert any("Crude Oil" in rule for rule in lessons["prompt_rules"])

    # 3. HTTP routes: /api/v1/accuracy/lessons & /api/v1/brief/today
    r_les = client.get("/api/v1/accuracy/lessons")
    assert r_les.status_code == 200
    assert r_les.json()["total"] >= 1

    # Seed a fresh today English news item so curated_rows is non-empty during /brief/today test
    today_news = NewsItem(
        source=source,
        source_id=source.id,
        external_id=uuid4().hex,
        title="OpenAI launches frontier model update for global developers",
        summary="OpenAI released an official update expanding reasoning and API throughput for developers worldwide.",
        url=f"https://example.invalid/{uuid4().hex}",
        published_at=datetime.now(timezone.utc),
        domain="ai",
    )
    db_session.add(today_news)
    db_session.commit()

    monkeypatch.setattr(quant_engine, "_fetch_histories_map", lambda *a, **kw: {})
    r_brief = client.get("/api/v1/brief/today")
    assert r_brief.status_code == 200
    body = r_brief.json()
    assert "feed" in body
    assert body["feed"]["curated_total"] >= 1
    assert body["feed"]["untranslated_count"] >= 1
    assert "portfolio" in body
    assert "accuracy" in body
    assert body["accuracy"]["lessons_count"] >= 1

    # 4. AI-Agent Discovery: /api/v1/agent/feed & /api/v1/llms.txt
    r_af = client.get("/api/v1/agent/feed?limit=5&include_market=false")
    assert r_af.status_code == 200
    af_body = r_af.json()
    assert af_body["schema"] == "futurelens.agent_feed.v1"
    assert len(af_body["curated_items"]) >= 1

    r_llms = client.get("/api/v1/llms.txt?base_url=https://demo.hf.space")
    assert r_llms.status_code == 200
    assert "FutureLens" in r_llms.text
    assert "https://demo.hf.space/api/v1/agent/feed" in r_llms.text
    assert "X-LLM-API-Key" in r_llms.text

    # 5. Expanded 75+ catalog + dynamic cashtag/A-share extraction + extra_tickers radar
    from app.services.market_anchor import map_text_to_tickers

    r_cat = client.get("/api/v1/quant/catalog")
    assert r_cat.status_code == 200
    assert r_cat.json()["total"] >= 70

    dyn = map_text_to_tickers("Analysts upgrade $SNOW and 688256.SS alongside NASDAQ: RKLB", limit=4)
    dyn_syms = {h["ticker"] for h in dyn}
    assert "SNOW" in dyn_syms
    assert "688256.SS" in dyn_syms
    assert "RKLB" in dyn_syms

    r_rad_extra = client.get("/api/v1/quant/radar?days=30&extra_tickers=RKLB,1810.HK")
    assert r_rad_extra.status_code == 200
    rad_syms = {a["ticker"] for a in r_rad_extra.json()["assets"]}
    assert "RKLB" in rad_syms
    assert "1810.HK" in rad_syms
