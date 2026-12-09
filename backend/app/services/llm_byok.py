"""BYOK (Bring Your Own Key) multi-model routing, connection testing, and selective high-signal auto-analysis."""
from __future__ import annotations

import ipaddress
import json
import time
from typing import Callable
from urllib.parse import urlsplit

import httpx
from fastapi import Request
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, joinedload

from app.adapters.llm import ModelAdapter, get_model_adapter
from app.config import Settings
from app.errors import AppError
from app.global_sources import catalog_source
from app.models import NewsItem, Source
from app.services.analysis import analyze_news

BYOK_HEADER_BASE_URL = "X-LLM-Base-URL"
BYOK_HEADER_API_KEY = "X-LLM-API-Key"
BYOK_HEADER_MODEL = "X-LLM-Model"

MODEL_PRESETS: list[dict] = [
    {
        "id": "deepseek-chat",
        "label": "DeepSeek-V3 (deepseek-chat)",
        "provider_name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "requires_api_key": True,
        "recommended_for": "性价比极高，适合日常新闻因果分析与多源卷宗",
    },
    {
        "id": "deepseek-reasoner",
        "label": "DeepSeek-R1 (deepseek-reasoner)",
        "provider_name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-reasoner",
        "requires_api_key": True,
        "recommended_for": "深度推理，适合二阶/三阶节点拓展与复杂推演",
    },
    {
        "id": "qwen-plus",
        "label": "通义千问 Qwen-Plus",
        "provider_name": "阿里云百炼 DashScope",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "requires_api_key": True,
        "recommended_for": "中文科技/财经理解优秀，支持长上下文",
    },
    {
        "id": "moonshot-kimi",
        "label": "Kimi (moonshot-v1-32k)",
        "provider_name": "月之暗面 Moonshot",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-32k",
        "requires_api_key": True,
        "recommended_for": "多源长卷宗聚合阅读",
    },
    {
        "id": "zhipu-glm4",
        "label": "智谱 GLM-4-Plus",
        "provider_name": "智谱 AI",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4-plus",
        "requires_api_key": True,
        "recommended_for": "中文因果结构化输出稳定",
    },
    {
        "id": "openai-gpt4o-mini",
        "label": "OpenAI GPT-4o-mini",
        "provider_name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "requires_api_key": True,
        "recommended_for": "低延迟轻量初筛与批量分析",
    },
    {
        "id": "openai-gpt41",
        "label": "OpenAI GPT-4.1",
        "provider_name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4.1",
        "requires_api_key": True,
        "recommended_for": "复杂多源冲突裁决与深度推演",
    },
    {
        "id": "openrouter",
        "label": "OpenRouter（任意模型网关）",
        "provider_name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "anthropic/claude-3.7-sonnet",
        "requires_api_key": True,
        "recommended_for": "一个 Key 切换 Claude / Gemini / GPT / Llama",
    },
    {
        "id": "ollama-local",
        "label": "本机 Ollama（免费零消耗）",
        "provider_name": "Local Ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:14b",
        "requires_api_key": False,
        "recommended_for": "本机离线免费批量分析，零 API 费用",
    },
]


class LLMConnectionTestRequest(BaseModel):
    base_url: str = Field(min_length=8, max_length=300)
    model: str = Field(min_length=1, max_length=120)
    api_key: str = Field(default="", max_length=300)


class AutoAnalyzeRequest(BaseModel):
    max_items: int = Field(default=3, ge=1, le=10)
    domain: str | None = None
    min_summary_chars: int = Field(default=30, ge=10, le=500)
    dry_run: bool = False


def validate_byok_base_url(raw_url: str) -> tuple[str, bool]:
    """Validate BYOK base URL with strict SSRF protection. Returns (cleaned_url, is_local_loopback)."""
    cleaned = raw_url.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if not parsed.scheme or not parsed.hostname or parsed.username or parsed.password:
        raise AppError("BYOK_URL_INVALID", "自定义模型 API 地址格式无效，禁止携带账号密码。", 422)

    host = parsed.hostname.lower()
    is_loopback = host in {"localhost", "127.0.0.1", "::1"}

    if parsed.scheme == "http":
        if not is_loopback:
            raise AppError("BYOK_URL_INVALID", "远端模型 API 必须使用 HTTPS（仅本机 localhost/127.0.0.1 允许 HTTP）。", 422)
        return cleaned, True

    if parsed.scheme != "https":
        raise AppError("BYOK_URL_INVALID", "模型 API 仅支持 HTTPS（本机回环地址除外）。", 422)

    # Block private, link-local, cloud-metadata, and reserved IP literals for HTTPS
    if not is_loopback:
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
                raise AppError("BYOK_URL_FORBIDDEN", "禁止将远端模型地址指向内网或云元数据 IP。", 422)
        except ValueError:
            # Domain name: block obvious local metadata hostnames
            if host.endswith(".internal") or host.endswith(".local") or host == "metadata.google.internal":
                raise AppError("BYOK_URL_FORBIDDEN", "禁止将模型地址指向内部保留域名。", 422)

    return cleaned, is_loopback


def build_byok_settings(
    base_settings: Settings,
    *,
    base_url: str,
    model: str,
    api_key: str = "",
) -> Settings:
    """Create a transient per-request Settings copy using user-supplied BYOK credentials (never persisted)."""
    cleaned_url, is_loopback = validate_byok_base_url(base_url)
    cleaned_model = model.strip()
    if not cleaned_model:
        raise AppError("BYOK_MODEL_REQUIRED", "使用自定义 API 时必须指定模型名称（X-LLM-Model）。", 422)
    cleaned_key = api_key.strip()
    if not is_loopback and not cleaned_key:
        raise AppError("BYOK_KEY_REQUIRED", "远端模型 API 必须提供 API Key（X-LLM-API-Key）。", 422)
    return base_settings.model_copy(
        update={
            "llm_provider": "openai-compatible",
            "llm_base_url": cleaned_url,
            "llm_model": cleaned_model,
            "llm_api_key": SecretStr(cleaned_key),
            # User brings their own key / local Ollama, so do not block on server-billed 0-call limit
            "llm_max_calls": max(base_settings.llm_max_calls, 10_000),
            "catalog_analysis_enabled": True,
        }
    )


def resolve_request_llm_settings(base_settings: Settings, request: Request | None) -> tuple[Settings, bool]:
    """If request includes BYOK headers, return transient overridden Settings; otherwise return base_settings unchanged."""
    if request is None:
        return base_settings, False
    base_url = (request.headers.get(BYOK_HEADER_BASE_URL) or "").strip()
    api_key = (request.headers.get(BYOK_HEADER_API_KEY) or "").strip()
    model = (request.headers.get(BYOK_HEADER_MODEL) or "").strip()
    if not (base_url or api_key or model):
        return base_settings, False
    if not base_url:
        raise AppError("BYOK_URL_REQUIRED", "请同时提供 X-LLM-Base-URL 与 X-LLM-Model。", 422)
    return build_byok_settings(base_settings, base_url=base_url, model=model, api_key=api_key), True


def check_llm_connection(
    base_settings: Settings,
    body: LLMConnectionTestRequest,
    *,
    client: httpx.Client | None = None,
) -> dict:
    """Verify connectivity and auth of user-supplied OpenAI-compatible credentials with a minimal ping."""
    effective = build_byok_settings(
        base_settings,
        base_url=body.base_url,
        model=body.model,
        api_key=body.api_key,
    )
    url = effective.llm_base_url.rstrip("/") + "/chat/completions"
    headers = {}
    if effective.llm_api_key.get_secret_value():
        headers["Authorization"] = f"Bearer {effective.llm_api_key.get_secret_value()}"

    payload = {
        "model": effective.llm_model,
        "messages": [
            {"role": "system", "content": "Return JSON: {\"ok\": true}"},
            {"role": "user", "content": "ping"},
        ],
        "temperature": 0,
        "max_tokens": 16,
    }
    started = time.perf_counter()

    def _do_post(http: httpx.Client):
        return http.post(url, headers=headers, json=payload)

    try:
        if client is not None:
            resp = _do_post(client)
        else:
            proxy = str(effective.outbound_proxy) if effective.outbound_proxy else None
            with httpx.Client(
                timeout=httpx.Timeout(min(effective.llm_timeout_seconds, 20.0)),
                follow_redirects=False,
                trust_env=False,
                proxy=proxy,
            ) as http:
                resp = _do_post(http)
        latency_ms = round((time.perf_counter() - started) * 1000)
        if resp.status_code in (401, 403):
            return {
                "ok": False,
                "model": effective.llm_model,
                "base_url": effective.llm_base_url,
                "latency_ms": latency_ms,
                "error_code": "LLM_AUTH_FAILED",
                "detail": f"API Key 鉴权失败（HTTP {resp.status_code}）。",
            }
        if resp.status_code == 402:
            return {
                "ok": False,
                "model": effective.llm_model,
                "base_url": effective.llm_base_url,
                "latency_ms": latency_ms,
                "error_code": "LLM_QUOTA_EXHAUSTED",
                "detail": "账户余额不足（HTTP 402）。",
            }
        if resp.status_code >= 400:
            return {
                "ok": False,
                "model": effective.llm_model,
                "base_url": effective.llm_base_url,
                "latency_ms": latency_ms,
                "error_code": "LLM_HTTP_ERROR",
                "detail": f"接口返回 HTTP {resp.status_code}，请核对 Base URL 与模型名。",
            }
        data = json.loads(resp.content)
        choices = data.get("choices") or []
        if not choices:
            return {
                "ok": False,
                "model": effective.llm_model,
                "base_url": effective.llm_base_url,
                "latency_ms": latency_ms,
                "error_code": "LLM_INVALID_OUTPUT",
                "detail": "接口未返回标准 OpenAI choices 结构。",
            }
        return {
            "ok": True,
            "model": effective.llm_model,
            "base_url": effective.llm_base_url,
            "latency_ms": latency_ms,
            "usage": data.get("usage") or {},
            "detail": "模型连接正常，可直接用于事件因果分析与节点深挖。",
        }
    except httpx.TimeoutException:
        return {
            "ok": False,
            "model": effective.llm_model,
            "base_url": effective.llm_base_url,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "error_code": "LLM_TIMEOUT",
            "detail": "连接超时，请检查网络或代理设置。",
        }
    except (httpx.HTTPError, ValueError):
        return {
            "ok": False,
            "model": effective.llm_model,
            "base_url": effective.llm_base_url,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "error_code": "LLM_NETWORK_ERROR",
            "detail": "无法连接到指定模型服务地址。",
        }


def auto_analyze_high_signal_news(
    db: Session,
    settings: Settings,
    *,
    max_items: int = 3,
    domain: str | None = None,
    min_summary_chars: int = 30,
    dry_run: bool = False,
    request_id: str | None = None,
    adapter_factory: Callable[[Settings], ModelAdapter] | None = None,
) -> dict:
    """Selectively auto-analyze top unanalyzed high-signal news items within a strict per-run budget cap."""
    priority = case(
        (Source.adapter_type == "aihot", 0),
        (Source.source_kind == "official", 1),
        (Source.source_kind == "research", 2),
        else_=3,
    )
    query = (
        select(NewsItem)
        .join(Source, NewsItem.source_id == Source.id)
        .options(joinedload(NewsItem.source), joinedload(NewsItem.event))
        .where(
            NewsItem.is_demo.is_(False),
            ~NewsItem.event.has(),
            ~Source.adapter_type.in_(("github_releases", "gdelt_doc")),
            ~Source.name.like("Eurostat%"),
            func.length(func.coalesce(NewsItem.summary, "")) >= min_summary_chars,
        )
        .order_by(priority.asc(), func.coalesce(NewsItem.published_at, NewsItem.fetched_at).desc(), NewsItem.id)
        .limit(max_items * 3)
    )
    if domain:
        query = query.where(NewsItem.domain == domain)

    raw_candidates = list(db.scalars(query).unique().all())
    candidates: list[NewsItem] = []
    for item in raw_candidates:
        if catalog_source(item.source) and not settings.catalog_analysis_enabled:
            continue
        candidates.append(item)
        if len(candidates) >= max_items:
            break

    if dry_run:
        return {
            "dry_run": True,
            "model": settings.llm_model or None,
            "selected": len(candidates),
            "analyzed": 0,
            "failed": 0,
            "candidates": [
                {
                    "news_id": str(n.id),
                    "source": n.source.name,
                    "domain": n.domain,
                    "title": n.title,
                    "published_at": n.published_at.isoformat() if n.published_at else None,
                }
                for n in candidates
            ],
            "results": [],
        }

    if not candidates:
        return {
            "dry_run": False,
            "model": settings.llm_model or None,
            "selected": 0,
            "analyzed": 0,
            "failed": 0,
            "results": [],
        }

    if adapter_factory is None and not settings.llm_configured:
        raise AppError("LLM_NOT_CONFIGURED", "未配置可用的模型 API（可通过服务端配置或请求头 BYOK 传入）。", 503)

    factory = adapter_factory or get_model_adapter
    results = []
    analyzed = 0
    failed = 0
    for idx, news in enumerate(candidates, 1):
        adapter = factory(settings)
        item_req_id = f"{request_id or 'auto'}-{idx}"
        try:
            event = analyze_news(db, news, adapter, settings, request_id=item_req_id)
            analyzed += 1
            results.append({
                "news_id": str(news.id),
                "title": news.title,
                "status": "succeeded",
                "event_id": str(event.id),
            })
        except AppError as exc:
            failed += 1
            results.append({
                "news_id": str(news.id),
                "title": news.title,
                "status": "failed",
                "error_code": exc.code,
                "detail": exc.message,
            })
            if exc.code in {"LLM_QUOTA_EXHAUSTED", "LLM_AUTH_FAILED", "LLM_CALL_LIMIT_REACHED", "LLM_NOT_CONFIGURED"}:
                break

    return {
        "dry_run": False,
        "model": settings.llm_model or None,
        "selected": len(candidates),
        "analyzed": analyzed,
        "failed": failed,
        "results": results,
    }
