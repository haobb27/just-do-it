from copy import deepcopy

import httpx
import pytest

from app.adapters.llm import OpenAICompatibleAdapter
from app.errors import AppError
from app.services.reading import has_material


def test_reader_is_read_only_and_rejects_title_only(client, news, db_session):
    news.domain = "macroeconomics"
    news.summary = ""
    db_session.flush()
    url = f"/api/v1/news/{news.id}"
    view = client.get(url + "/reading").json()
    assert view["state"] == "insufficient" and not view["can_analyze"]
    assert view["news"]["domain"] == "macroeconomics" and view["news"]["event_id"] is None
    assert client.post(url + "/analyze").json()["error"]["code"] == "INSUFFICIENT_MATERIAL"


def test_local_adapter_requires_literal_loopback(settings):
    local = settings.model_copy(update={"llm_provider": "local-llama", "llm_model": "local"})
    for value in ("https://remote.invalid/v1", "http://127.0.0.1@remote.invalid/v1"):
        local.llm_base_url = value
        assert not local.llm_configured
    local.llm_base_url = "http://127.0.0.1:8012/v1"
    assert local.llm_configured


def test_provider_quota_is_distinct_from_rate_limit(llm_settings, article_data):
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(
        429, json={"error": {"code": "insufficient_quota"}}))) as client:
        with pytest.raises(AppError) as error:
            OpenAICompatibleAdapter(llm_settings, client).analyze(article_data)
    assert error.value.code == "LLM_QUOTA_EXHAUSTED"


def test_english_and_chinese_material():
    assert has_material("联合王国政府宣布向人工智能研发计划投入资金。")
    assert has_material("", "The programme includes three new partner universities.")
    assert not has_material("More soon.")


def test_page_passage_candidates_use_exact_original(article_data):
    from app.evidence import evidence_candidates
    source = deepcopy(article_data)
    previous = evidence_candidates(source)
    source["page_excerpt"] = "Additional evidence from the saved official page."
    candidates = evidence_candidates(source)
    assert candidates[:-1] == previous
    assert candidates[-1]["text"] == source["page_excerpt"]
    assert candidates[-1]["url"] == source["url"] and candidates[-1]["is_fragment"]
