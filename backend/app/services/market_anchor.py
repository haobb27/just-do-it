"""Global market asset ticker mapping, Yahoo Finance quote anchor, and probabilistic decay engine."""
from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from app.config import Settings

# Curated global asset universe mapped from real entities/themes across AI, Macro, Geopolitics & Energy
ASSET_CATALOG: list[dict[str, Any]] = [
    {"ticker": "NVDA", "name_zh": "英伟达", "sector": "AI 芯片", "pattern": r"(?i)\b(?:nvidia|nvda|gpu|cuda|h100|b200|blackwell|rubin)\b|英伟达|算力芯片"},
    {"ticker": "MSFT", "name_zh": "微软", "sector": "AI 与云", "pattern": r"(?i)\b(?:microsoft|msft|azure|copilot|openai)\b|微软"},
    {"ticker": "GOOGL", "name_zh": "谷歌 Alphabet", "sector": "AI 与搜索", "pattern": r"(?i)\b(?:google|alphabet|deepmind|gemini|nano banana)\b|谷歌"},
    {"ticker": "AMZN", "name_zh": "亚马逊 AWS", "sector": "云计算", "pattern": r"(?i)\b(?:amazon|aws|bedrock|anthropic)\b|亚马逊|云服务"},
    {"ticker": "META", "name_zh": "Meta", "sector": "AI 与社交", "pattern": r"(?i)\b(?:meta|llama|facebook|instagram)\b"},
    {"ticker": "AAPL", "name_zh": "苹果", "sector": "消费电子", "pattern": r"(?i)\b(?:apple|iphone|mac|siri)\b|苹果"},
    {"ticker": "TSLA", "name_zh": "特斯拉", "sector": "智驾与机器人", "pattern": r"(?i)\b(?:tesla|musk|robotaxi|fsd|optimus)\b|特斯拉|马斯克|自动驾驶"},
    {"ticker": "AMD", "name_zh": "AMD", "sector": "半导体", "pattern": r"(?i)\b(?:amd|instinct|radeon)\b"},
    {"ticker": "TSM", "name_zh": "台积电", "sector": "晶圆代工", "pattern": r"(?i)\b(?:tsmc|taiwan semiconductor|foundry|chiplet)\b|台积电|晶圆"},
    {"ticker": "SMH", "name_zh": "半导体 ETF", "sector": "芯片产业链", "pattern": r"(?i)\b(?:semiconductor|chip|chips|wafer|export control|gpu smuggl)\b|半导体|芯片|光刻|算力"},
    {"ticker": "QQQ", "name_zh": "纳斯达克100 ETF", "sector": "科技大盘", "pattern": r"(?i)\b(?:nasdaq|big tech|ai agent|llm|foundation model|software|saas|cloud)\b|大模型|智能体|人工智能|科技股|云计算"},
    {"ticker": "TLT", "name_zh": "20年美债 ETF", "sector": "利率与债市", "pattern": r"(?i)\b(?:fed\b|federal reserve|interest rate|rate cut|rate hike|treasury|yield|ecb|central bank|inflation|cpi)\b|美联储|利率|降息|加息|美债|通胀|央行"},
    {"ticker": "SPY", "name_zh": "标普500 ETF", "sector": "美股大盘", "pattern": r"(?i)\b(?:s&p 500|wall street|recession|gdp|tariff|unemployment|economy)\b|美股|标普|衰退|关税|宏观经济"},
    {"ticker": "GLD", "name_zh": "黄金 ETF", "sector": "避险资产", "pattern": r"(?i)\b(?:gold|safe haven|geopolitic|missile|strike|war|conflict|sanction)\b|黄金|避险|导弹|冲突|制裁|地缘"},
    {"ticker": "USO", "name_zh": "原油 ETF", "sector": "全球能源", "pattern": r"(?i)\b(?:oil|crude|opec|hormuz|iran|iraq|petroleum|brent|wti)\b|原油|石油|霍尔木兹|伊朗|油价"},
    {"ticker": "XLE", "name_zh": "能源板块 ETF", "sector": "能源电力", "pattern": r"(?i)\b(?:energy|natural gas|fossil|power grid|electricity|data center power|nuclear)\b|天然气|能源|电网|电力|核电"},
    {"ticker": "BTC-USD", "name_zh": "比特币", "sector": "加密资产", "pattern": r"(?i)\b(?:bitcoin|btc|crypto|stablecoin|wallet|blockchain|kalshi|polymarket)\b|比特币|加密|区块链"},
    {"ticker": "ITA", "name_zh": "军工航空 ETF", "sector": "国防安全", "pattern": r"(?i)\b(?:defense|defence|military|drone|nato|pentagon|missile|cybersecurity)\b|军工|国防|无人机|北约|网络安全"},
]

_COMPILED_ASSETS = [(item["ticker"], item["name_zh"], item["sector"], re.compile(item["pattern"])) for item in ASSET_CATALOG]
_QUOTE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SECONDS = 300.0


DOMAIN_FALLBACK_TICKERS: dict[str, list[str]] = {
    "ai": ["NVDA", "QQQ", "SMH"],
    "technology_policy": ["SMH", "NVDA", "QQQ"],
    "macroeconomics": ["SPY", "TLT", "GLD"],
    "finance": ["SPY", "TLT", "BTC-USD"],
    "geopolitics": ["GLD", "USO", "ITA"],
    "international_politics": ["GLD", "USO", "SPY"],
    "policy_regulation": ["QQQ", "SPY", "TLT"],
    "energy_climate": ["USO", "XLE", "GLD"],
}


def map_text_to_tickers(*texts: str, domain: str | None = None, limit: int = 3) -> list[dict[str, str]]:
    """Deterministically map news/event/impact text to relevant global market tickers (with domain benchmark fallback)."""
    combined = " ".join(t for t in texts if t)
    hits: list[dict[str, str]] = []
    seen: set[str] = set()
    if combined.strip():
        for ticker, name_zh, sector, regex in _COMPILED_ASSETS:
            if regex.search(combined):
                hits.append({"ticker": ticker, "name_zh": name_zh, "sector": sector})
                seen.add(ticker)
                if len(hits) >= limit:
                    return hits
    if domain and len(hits) < min(2, limit):
        by_ticker = {a["ticker"]: a for a in ASSET_CATALOG}
        for tk in DOMAIN_FALLBACK_TICKERS.get(domain, ["SPY", "QQQ"]):
            if tk not in seen and tk in by_ticker:
                info = by_ticker[tk]
                hits.append({"ticker": tk, "name_zh": info["name_zh"], "sector": info["sector"]})
                seen.add(tk)
                if len(hits) >= min(2, limit):
                    break
    return hits


def fetch_yahoo_quote(
    ticker: str,
    settings: Settings | None = None,
    *,
    client: httpx.Client | None = None,
) -> dict[str, Any] | None:
    """Fetch latest daily price & 1D/5D change from Yahoo Finance public chart API (5-min cached)."""
    sym = ticker.strip().upper()
    if not re.match(r"^[A-Z0-9.\-^=]{1,14}$", sym):
        return None

    now_mono = time.monotonic()
    if client is None and sym in _QUOTE_CACHE:
        ts, cached = _QUOTE_CACHE[sym]
        if now_mono - ts < _CACHE_TTL_SECONDS:
            return dict(cached)

    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=10d&interval=1d"
    headers = {"User-Agent": "Mozilla/5.0 (FutureLens Market Anchor)"}
    try:
        if client is not None:
            resp = client.get(url, headers=headers)
        else:
            proxy = str(settings.outbound_proxy) if settings and settings.outbound_proxy else None
            with httpx.Client(timeout=httpx.Timeout(8.0), follow_redirects=False, trust_env=False, proxy=proxy) as http:
                resp = http.get(url, headers=headers)
        if resp.status_code != 200:
            return None
        payload = json.loads(resp.content)
        result = (payload.get("chart") or {}).get("result") or []
        if not result:
            return None
        meta = result[0].get("meta") or {}
        closes_raw = (((result[0].get("indicators") or {}).get("quote") or [{}])[0]).get("close") or []
        closes = [float(c) for c in closes_raw if isinstance(c, (int, float)) and c > 0]
        price = float(meta.get("regularMarketPrice") or (closes[-1] if closes else 0.0))
        if price <= 0:
            return None
        prev_close = float(meta.get("chartPreviousClose") or (closes[-2] if len(closes) >= 2 else price))
        day_prev = closes[-2] if len(closes) >= 2 else prev_close
        change_1d = round(((price - day_prev) / day_prev) * 100.0, 2) if day_prev > 0 else 0.0
        change_5d = round(((price - closes[0]) / closes[0]) * 100.0, 2) if closes and closes[0] > 0 else 0.0

        info = next((a for a in ASSET_CATALOG if a["ticker"] == sym), None)
        quote = {
            "ticker": sym,
            "name_zh": info["name_zh"] if info else sym,
            "sector": info["sector"] if info else "全球资产",
            "price": round(price, 2),
            "currency": meta.get("currency") or "USD",
            "change_1d_pct": change_1d,
            "change_5d_pct": change_5d,
        }
        if client is None:
            _QUOTE_CACHE[sym] = (now_mono, quote)
        return quote
    except Exception:
        return None


def compute_impact_probability(
    *,
    depth_layer: int,
    parent_probability: int | None,
    kind: str,
    direction: str,
    uncertainties_count: int = 1,
    source_count: int = 1,
) -> tuple[int, int, str]:
    """Compute honest, strictly decaying probability (NEVER 100%!). Returns (prob_pct, conditional_pct, formula_zh)."""
    # Base conditional transmission probability for this step (never 100%!)
    base_cond = 72 if depth_layer <= 1 else (64 if depth_layer == 2 else 56)
    if kind == "assumption":
        base_cond -= 14
    elif kind in ("official_statement", "fact"):
        base_cond += 5

    if direction in ("mixed", "unknown"):
        base_cond -= 6

    if source_count >= 3:
        base_cond += 5
    elif source_count == 2:
        base_cond += 3

    base_cond -= min(12, max(0, uncertainties_count - 1) * 4)
    cond_pct = max(38, min(84, base_cond))

    if depth_layer <= 1 or parent_probability is None:
        prob = max(42, min(84, cond_pct))
        formula = f"直接传导概率约 {prob}%（综合信源印证与 {max(1, uncertainties_count)} 项不确定因素，上限不超过 84%）"
        return prob, cond_pct, formula

    # Strict multiplicative decay from parent: P(child) = P(parent) * cond_pct, strictly lower than parent!
    raw = round(parent_probability * (cond_pct / 100.0))
    prob = max(8, min(parent_probability - 6, raw))
    formula = f"综合概率约 {prob}%（上层 {parent_probability}% × 本步传导约 {cond_pct}%，越往后不确定性逐级递减）"
    return prob, cond_pct, formula
