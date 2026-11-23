"""RSS/Atom adapter tests using only in-process HTTP stubs."""

import hashlib
from datetime import datetime, timezone

import httpx
import pytest

from app.adapters.sources import RSSAdapter, get_source_adapter, plain_text
from app.errors import AppError

FEED_URL = "https://openai.com/news/rss.xml"
RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>TEST ONLY RSS</title><link>https://openai.com</link>
<description>Hand-authored test stub</description><item>
<guid>test-only-rss-1</guid><title>Test &amp; release</title>
<link>https://openai.com/test-only/release</link>
<description><![CDATA[<p>A <strong>small</strong> release &amp; notes.</p>]]></description>
<pubDate>Thu, 19 Nov 2026 09:30:00 GMT</pubDate>
</item></channel></rss>"""
ATOM = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>TEST ONLY Atom</title>
<id>urn:test-only:feed</id><updated>2026-11-20T10:00:00Z</updated><entry>
<id>urn:test-only:entry</id><title>Test Atom release</title>
<link rel="alternate" href="https://huggingface.co/blog/test-only"/>
<summary type="html">&lt;p&gt;Test &lt;b&gt;Atom&lt;/b&gt; summary.&lt;/p&gt;</summary>
<updated>2026-11-20T10:00:00+02:00</updated>
</entry></feed>"""


@pytest.mark.parametrize(
    ("document", "title", "summary", "url", "published", "external_id"),
    [
        (
            RSS,
            "Test & release",
            "A small release & notes.",
            "https://openai.com/test-only/release",
            datetime(2026, 11, 19, 9, 30, tzinfo=timezone.utc),
            "test-only-rss-1",
        ),
        (
            ATOM,
            "Test Atom release",
            "Test Atom summary.",
            "https://huggingface.co/blog/test-only",
            datetime(2026, 11, 20, 8, tzinfo=timezone.utc),
            "urn:test-only:entry",
        ),
    ],
    ids=["rss", "atom-updated-only"],
)
def test_fetch_rss_and_atom(settings, document, title, summary, url, published, external_id):
    requests = []

    def handler(request):
        requests.append(request)
        assert request.method == "GET"
        assert request.headers["user-agent"].startswith("FutureLens/")
        assert "application/atom+xml" in request.headers["accept"]
        assert "authorization" not in request.headers
        return httpx.Response(200, content=document)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter = RSSAdapter(settings, client)
        first = adapter.fetch(FEED_URL)
        assert adapter.fetch(FEED_URL) == first
    assert len(requests) == 2
    assert len(first) == 1
    article = first[0]
    assert (article.title, article.summary, article.url, article.published_at) == (
        title,
        summary,
        url,
        published if document == RSS else None,
    )
    assert article.source_updated_at == (published if document == ATOM else None)
    assert article.external_id == hashlib.sha256(external_id.encode()).hexdigest()


def test_plain_text_removes_executable_and_hidden_markup():
    value = """<p>Hello&nbsp; <strong>world</strong></p>
    <script>stolen()</script><style>.secret {display: block}</style>
    <iframe>iframe secret</iframe><noscript>hidden secret</noscript><p>&amp; goodbye</p>"""
    assert plain_text(value, 200) == "Hello world & goodbye"
    assert plain_text(value, 5) == "Hello"


def test_rss_html_is_cleaned_and_fields_are_bounded(settings):
    document = RSS.replace(b"Test &amp; release", b"<b>" + b"T" * 700 + b"</b>")
    document = document.replace(
        b"<p>A <strong>small</strong> release &amp; notes.</p>",
        b"<script>stolen()</script><style>secret</style><p>" + b"S" * 900 + b"</p>",
    )
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=document))
    ) as client:
        article = RSSAdapter(settings, client).fetch(FEED_URL)[0]
    assert article.title == "T" * 500
    assert article.summary == "S" * 600


@pytest.mark.parametrize("replacement", [b"", b"<pubDate>not a date</pubDate>"])
def test_missing_or_invalid_publication_is_not_fabricated(settings, replacement):
    document = RSS.replace(b"<pubDate>Thu, 19 Nov 2026 09:30:00 GMT</pubDate>", replacement)
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=document))
    ) as client:
        assert RSSAdapter(settings, client).fetch(FEED_URL)[0].published_at is None


def test_url_is_stable_external_id_when_guid_is_missing(settings):
    document = RSS.replace(b"<guid>test-only-rss-1</guid>", b"")
    article = RSSAdapter(settings).parse(document)[0]
    assert article.external_id == hashlib.sha256(article.url.encode()).hexdigest()


@pytest.mark.parametrize(
    "body",
    [b"", b"not XML", b"<html><body>upstream login</body></html>", b"<rss><channel>"],
    ids=["empty-body", "plain-text", "html", "truncated-xml"],
)
def test_invalid_xml_is_rejected_without_demo_fallback(settings, body):
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body))
    ) as client:
        with pytest.raises(AppError) as error:
            RSSAdapter(settings, client).fetch(FEED_URL)
    assert error.value.code == "FEED_INVALID"
    assert error.value.status_code == 502


@pytest.mark.parametrize(
    "declaration", [b'<!DOCTYPE rss SYSTEM "file:///etc/passwd">', b'<!ENTITY x "test">']
)
def test_xml_entity_declarations_are_rejected(settings, declaration):
    with pytest.raises(AppError) as error:
        RSSAdapter(settings).parse(declaration + RSS)
    assert error.value.code == "FEED_UNSAFE_XML"


def test_streamed_response_exceeding_limit_is_rejected(settings):
    class TestOnlyChunks(httpx.SyncByteStream):
        def __iter__(self):
            yield b"x" * 600
            yield b"x" * 600

    settings.feed_max_bytes = 1000
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, stream=TestOnlyChunks(), headers={"content-length": "10"})
        )
    ) as client:
        with pytest.raises(AppError) as error:
            RSSAdapter(settings, client).fetch(FEED_URL)
    assert error.value.code == "FEED_TOO_LARGE"


def test_response_at_exact_size_limit_is_allowed(settings):
    settings.feed_max_bytes = 1000
    document = RSS + b" " * (1000 - len(RSS))
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=document))
    ) as client:
        assert len(RSSAdapter(settings, client).fetch(FEED_URL)) == 1


@pytest.mark.parametrize(
    ("exception", "code"),
    [
        (httpx.ReadTimeout, "FEED_TIMEOUT"),
        (httpx.ConnectTimeout, "FEED_TIMEOUT"),
        (httpx.ConnectError, "FEED_NETWORK_ERROR"),
        (httpx.RemoteProtocolError, "FEED_NETWORK_ERROR"),
    ],
)
def test_timeout_and_network_errors_are_normalized(settings, exception, code):
    def handler(request):
        raise exception("TEST ONLY upstream failure", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AppError) as error:
            RSSAdapter(settings, client).fetch(FEED_URL)
    assert error.value.code == code
    assert error.value.status_code == 502


@pytest.mark.parametrize("status", [401, 403, 404, 429, 500, 503])
def test_http_errors_do_not_return_articles(settings, status):
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(status, content=RSS))
    ) as client:
        with pytest.raises(AppError) as error:
            RSSAdapter(settings, client).fetch(FEED_URL)
    assert error.value.code == ("FEED_RATE_LIMITED" if status == 429 else "FEED_HTTP_ERROR")
    if status != 429:
        assert str(status) in error.value.message
        assert "演示" in error.value.message


FORBIDDEN_URLS = [
    "https://evil.invalid/feed",
    "https://openai.com.evil.invalid/feed",
    "https://127.0.0.1/feed",
    "https://[::1]/feed",
    "http://169.254.169.254/latest/meta-data",
    "https://localhost/feed",
    "http://openai.com/news/rss.xml",
    "https://openai.com:444/feed",
    "https://user:password@openai.com/feed",
    "https://openai.com@evil.invalid/feed",
]


@pytest.mark.parametrize("target", FORBIDDEN_URLS)
def test_redirect_to_non_allowed_target_is_blocked_before_request(settings, target):
    visited = []

    def handler(request):
        visited.append(str(request.url))
        return httpx.Response(302, headers={"location": target})

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
        with pytest.raises(AppError) as error:
            RSSAdapter(settings, client).fetch(FEED_URL)
    assert error.value.code == "FEED_URL_FORBIDDEN"
    assert visited == [FEED_URL], "The forbidden host must never receive an HTTP request"


@pytest.mark.parametrize("target", FORBIDDEN_URLS)
def test_initial_non_allowed_feed_is_not_requested(settings, target):
    def handler(request):
        pytest.fail("Forbidden initial feed URL reached the transport")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AppError) as error:
            RSSAdapter(settings, client).fetch(target)
    assert error.value.code == "FEED_URL_FORBIDDEN"


@pytest.mark.parametrize("target", ["/redirected.xml", "https://huggingface.co/blog/feed.xml"])
def test_allowed_redirects_are_followed(settings, target):
    visited = []

    def handler(request):
        visited.append(str(request.url))
        if len(visited) == 1:
            return httpx.Response(307, headers={"location": target})
        return httpx.Response(200, content=ATOM)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert len(RSSAdapter(settings, client).fetch(FEED_URL)) == 1
    assert visited == [FEED_URL, "https://openai.com/redirected.xml" if target.startswith("/") else target]


def test_redirect_loop_has_a_fixed_request_budget(settings):
    visited = []

    def handler(request):
        visited.append(request.url)
        return httpx.Response(301, headers={"location": FEED_URL})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AppError) as error:
            RSSAdapter(settings, client).fetch(FEED_URL)
    assert error.value.code == "FEED_REDIRECT_LIMIT"
    assert len(visited) == 4


@pytest.mark.parametrize(
    "url", ["javascript:alert(1)", "file:///secret", "https://user:pass@example.com/item", ""]
)
def test_items_without_public_article_links_are_rejected(settings, url):
    document = RSS.replace(b"https://openai.com/test-only/release", url.encode())
    with pytest.raises(AppError) as error:
        RSSAdapter(settings).parse(document)
    assert error.value.code == "FEED_NO_VALID_ITEMS"


def test_empty_feed_is_valid_and_item_limit_is_respected(settings):
    start, rest = RSS.split(b"<item>", 1)
    entry, end = rest.split(b"</item>", 1)
    assert RSSAdapter(settings).parse(start + end) == []
    settings.feed_max_items = 1
    assert len(RSSAdapter(settings).parse(start + (b"<item>" + entry + b"</item>") * 3 + end)) == 1


def test_adapter_registry_is_explicit(settings):
    assert isinstance(get_source_adapter("rss", settings), RSSAdapter)
    with pytest.raises(AppError) as error:
        get_source_adapter("arbitrary-url", settings)
    assert error.value.code == "SOURCE_ADAPTER_UNSUPPORTED"
