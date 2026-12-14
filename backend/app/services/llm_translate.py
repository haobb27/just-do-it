"""Low-cost batched LLM translation for foreign official/global news into TranslationCache."""
from __future__ import annotations

import json
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, joinedload

from app.config import Settings
from app.errors import AppError
from app.models import NewsItem, Source, utcnow
from app.services.translations import language as detect_language, news_tasks, news_translations
from app.translation_models import TranslationCache

TRANSLATE_SYSTEM_PROMPT = """You are a senior Chinese technology & finance news translator.
Translate each input item's English `title` and `summary` into crisp, natural, journalistic Simplified Chinese.
Rules:
1. Keep proper nouns, model names, company names, and technical abbreviations natural (e.g., OpenAI, Anthropic, Google, NVIDIA, GPT-6, Claude, Hugging Face, PQC, API, SEC).
2. Be accurate and concise; never invent facts, figures, or commentary not in the source text.
3. If `summary` is empty, return an empty string for `summary_zh`.
4. Return ONLY one JSON object matching: {"items": [{"id": "<exact input id>", "title_zh": "...", "summary_zh": "..."}]}.
"""


class TranslateBatchRequest(BaseModel):
    limit: int = Field(default=15, ge=1, le=40)
    exclude_aggregators: bool = True
    news_ids: list[UUID] | None = Field(default=None, max_length=40)


class TranslatedItem(BaseModel):
    id: str
    title_zh: str = Field(min_length=1, max_length=600)
    summary_zh: str = Field(default="", max_length=2500)


class TranslateBatchOutput(BaseModel):
    items: list[TranslatedItem]


def _strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        nl = cleaned.find("\n")
        if nl != -1:
            cleaned = cleaned[nl + 1 :]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
        cleaned = cleaned.strip()
    return cleaned


def _call_translate_llm(
    settings: Settings,
    payload_items: list[dict],
    *,
    client: httpx.Client | None = None,
) -> TranslateBatchOutput:
    if not settings.llm_configured:
        raise AppError("LLM_NOT_CONFIGURED", "未配置可用的模型 API，无法批量翻译外文资讯。", 503)
    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    parsed = urlsplit(url)
    if (
        parsed.username
        or parsed.password
        or not parsed.hostname
        or (
            parsed.scheme != "https"
            and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"})
        )
    ):
        raise AppError("LLM_CONFIG_INVALID", "模型 API 地址配置无效。", 503)

    headers = {}
    if settings.llm_api_key.get_secret_value():
        headers["Authorization"] = f"Bearer {settings.llm_api_key.get_secret_value()}"

    target_max = min(max(settings.llm_max_tokens, 8192), 16384)
    token_candidates = [target_max, 8192, 4096] if target_max > 8192 else [target_max, 4096] if target_max > 4096 else [target_max]

    def _post_with_fallback(http: httpx.Client) -> httpx.Response:
        last_resp: httpx.Response | None = None
        for idx, tok_limit in enumerate(token_candidates):
            body = {
                "model": settings.llm_model,
                "messages": [
                    {"role": "system", "content": TRANSLATE_SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps({"items": payload_items}, ensure_ascii=False)},
                ],
                "temperature": 0,
                "max_tokens": tok_limit,
                "response_format": {"type": "json_object"},
            }
            resp = http.post(url, headers=headers, json=body)
            last_resp = resp
            if resp.status_code == 400 and idx + 1 < len(token_candidates):
                err_text = resp.text.lower()
                if "max_tokens" in err_text or "token" in err_text or "range" in err_text or "limit" in err_text:
                    continue
            return resp
        assert last_resp is not None
        return last_resp

    try:
        if client is not None:
            resp = _post_with_fallback(client)
        else:
            proxy = str(settings.outbound_proxy) if settings.outbound_proxy and settings.llm_provider != "local-llama" else None
            with httpx.Client(
                timeout=httpx.Timeout(min(max(settings.llm_timeout_seconds, 90.0), 150.0)),
                follow_redirects=False,
                trust_env=False,
                proxy=proxy,
            ) as http:
                resp = _post_with_fallback(http)
        resp.raise_for_status()
        raw = json.loads(resp.content)
        content = raw["choices"][0]["message"]["content"]
        return TranslateBatchOutput.model_validate_json(_strip_json_fences(content))
    except httpx.TimeoutException as exc:
        raise AppError("LLM_TIMEOUT", "批量翻译请求超时，请稍后重试。", 504) from exc
    except httpx.HTTPStatusError as exc:
        raise AppError("LLM_HTTP_ERROR", f"翻译接口返回 HTTP {exc.response.status_code}。", 502) from exc
    except Exception as exc:
        raise AppError("LLM_INVALID_OUTPUT", "翻译返回格式异常，未写入缓存。", 502) from exc


def _needs_zh_translation(item: NewsItem, state) -> bool:
    if not news_tasks(item):
        return False
    title = (item.title or "").strip()
    if not title:
        return False
    if detect_language(title) == "zh":
        return False
    if state is None:
        return True
    if state.status == "translated" and (state.title_zh or "").strip():
        return False
    return state.status in {"pending", "failed"} or not (state.title_zh or "").strip()


def translate_news_batch(
    db: Session,
    settings: Settings,
    *,
    limit: int = 15,
    exclude_aggregators: bool = True,
    news_ids: list[UUID] | None = None,
    client: httpx.Client | None = None,
) -> dict:
    """Batch-translate pending English direct/official news items across all global domains into permanent TranslationCache."""
    priority = case(
        (Source.source_kind == "official", 0),
        (Source.source_kind == "research", 1),
        (Source.source_kind.in_(("media", "publisher")), 2),
        else_=3,
    )

    pool: list[NewsItem] = []
    seen_ids: set[UUID] = set()

    # 1. Prioritize explicitly requested on-screen news_ids so visible homepage English cards translate first!
    if news_ids:
        unique_req_ids: list[UUID] = []
        for nid in news_ids:
            if nid not in seen_ids:
                seen_ids.add(nid)
                unique_req_ids.append(nid)
        if unique_req_ids:
            req_rows = list(
                db.scalars(
                    select(NewsItem)
                    .options(joinedload(NewsItem.source))
                    .where(NewsItem.id.in_(unique_req_ids), NewsItem.is_demo.is_(False))
                ).unique().all()
            )
            by_req_id = {n.id: n for n in req_rows}
            for nid in unique_req_ids:
                if nid in by_req_id:
                    pool.append(by_req_id[nid])

    # 2. Fill remaining candidates from the latest global pool
    query = (
        select(NewsItem)
        .join(Source, NewsItem.source_id == Source.id)
        .options(joinedload(NewsItem.source))
        .where(
            NewsItem.is_demo.is_(False),
            ~Source.adapter_type.in_(("github_releases", "gdelt_doc")),
            ~Source.name.like("Eurostat%"),
        )
        .order_by(func.coalesce(NewsItem.published_at, NewsItem.fetched_at).desc(), priority.asc(), NewsItem.id)
        .limit(max(limit * 12, 280))
    )
    if exclude_aggregators:
        query = query.where(Source.source_kind != "aggregator")

    for item in db.scalars(query).unique().all():
        if item.id not in seen_ids:
            seen_ids.add(item.id)
            pool.append(item)

    existing_states = news_translations(db, pool)

    pending_news: list[NewsItem] = []
    for item in pool:
        st = existing_states.get(item.id)
        if _needs_zh_translation(item, st):
            pending_news.append(item)
        if len(pending_news) >= limit:
            break

    if not pending_news:
        return {
            "scanned": len(pool),
            "pending_found": 0,
            "translated": 0,
            "model": settings.llm_model or None,
            "items": [],
        }

    # Chunk into small batches of 8 items so thinking/JSON models never truncate mid-batch
    chunk_size = 8
    now = utcnow()
    method = f"llm:{settings.llm_model}"
    saved_items: list[dict] = []
    last_error: AppError | None = None

    for start in range(0, len(pending_news), chunk_size):
        chunk = pending_news[start : start + chunk_size]
        payload_items = [
            {
                "id": str(n.id),
                "source": n.source.name if n.source else "Source",
                "title": (n.title or "")[:300],
                "summary": (n.summary or "")[:700],
            }
            for n in chunk
        ]
        try:
            output = _call_translate_llm(settings, payload_items, client=client)
        except AppError as exc:
            last_error = exc
            if saved_items:
                break
            raise

        by_id: dict[UUID, NewsItem] = {n.id: n for n in chunk}
        for tr in output.items:
            try:
                uid = UUID(tr.id)
            except ValueError:
                continue
            news = by_id.get(uid)
            if news is None:
                continue
            tasks = news_tasks(news)
            if not tasks:
                continue

            translated_fields = {"title_zh": tr.title_zh.strip(), "summary_zh": tr.summary_zh.strip()}
            for task in tasks:
                content = {k: translated_fields.get(k, "") for k in task.values}
                if not any(v for v in content.values()):
                    continue
                stmt = (
                    insert(TranslationCache)
                    .values(
                        key=task.key,
                        news_id=news.id,
                        source_hash=task.source_hash,
                        source_language="en",
                        status="translated",
                        method=method,
                        content=content,
                        updated_at=now,
                    )
                    .on_conflict_do_update(
                        index_elements=["key"],
                        set_={
                            "status": "translated",
                            "method": method,
                            "content": content,
                            "updated_at": now,
                        },
                    )
                )
                db.execute(stmt)

            saved_items.append({
                "news_id": str(news.id),
                "source": news.source.name if news.source else "Source",
                "title_zh": translated_fields["title_zh"],
            })
        db.commit()

    if not saved_items and last_error is not None:
        raise last_error

    return {
        "scanned": len(pool),
        "pending_found": len(pending_news),
        "translated": len(saved_items),
        "model": settings.llm_model or None,
        "items": saved_items,
    }
