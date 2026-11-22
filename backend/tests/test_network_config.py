import httpx
import pytest

from app.adapters.llm import OpenAICompatibleAdapter
from app.adapters.sources import RSSAdapter
from app.config import Settings
from app.errors import AppError


def test_source_client_ignores_ambient_invalid_no_proxy(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "localhost,[::1],::1")
    seen = {}
    original = httpx.Client

    def client(**kwargs):
        seen.update(kwargs)
        return original(**kwargs)

    monkeypatch.setattr(httpx, "Client", client)
    adapter = RSSAdapter(Settings(_env_file=None))
    monkeypatch.setattr(adapter, "_fetch", lambda client, url: [])
    assert adapter.fetch("https://openai.com/news/rss.xml") == []
    assert seen["trust_env"] is False and seen["proxy"] is None


def test_model_client_uses_explicit_proxy(monkeypatch):
    seen = {}
    original = httpx.Client

    def client(**kwargs):
        seen.update(kwargs)
        return original(**kwargs)

    monkeypatch.setattr(httpx, "Client", client)
    adapter = OpenAICompatibleAdapter(
        Settings(
            _env_file=None,
            llm_provider="openai-compatible",
            llm_base_url="https://example.org/v1",
            llm_model="test",
            llm_api_key="test-only",
            outbound_proxy="http://127.0.0.1:7890",
        )
    )
    monkeypatch.setattr(adapter, "_request", lambda client, url, source: "stub-only")
    assert adapter.analyze({}) == "stub-only"
    assert seen["trust_env"] is False
    assert seen["proxy"] == "http://127.0.0.1:7890/"


@pytest.mark.parametrize(
    "exception,stage",
    [
        (httpx.ConnectTimeout, "连接/TLS"),
        (httpx.ReadTimeout, "读取响应"),
        (httpx.WriteTimeout, "发送请求"),
        (httpx.PoolTimeout, "等待连接池"),
        (httpx.TimeoutException, "网络请求"),
    ],
)
def test_feed_timeout_stage_is_safe_and_not_retried(exception, stage):
    calls = []

    def timeout(request):
        calls.append(request.url)
        raise exception("PRIVATE_NETWORK_DETAIL_MUST_NOT_LEAK")

    with httpx.Client(transport=httpx.MockTransport(timeout)) as client:
        with pytest.raises(AppError) as error:
            RSSAdapter(Settings(_env_file=None), client=client).fetch("https://huggingface.co/blog/feed.xml")
    assert error.value.code == "FEED_TIMEOUT"
    assert stage in error.value.message
    assert "PRIVATE_NETWORK" not in error.value.message
    assert len(calls) == 1
