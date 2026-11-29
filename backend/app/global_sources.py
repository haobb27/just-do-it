"""Reviewed endpoints for the independent global-news pilot."""
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class GlobalSource:
    name: str
    adapter: str
    endpoint: str
    website: str
    license_url: str
    category: str
    domain: str
    attribution: str
    summary: bool = True
    kind: str = "official"
    frequency: str = "按官方发布节奏"
    # This is the isolated editorial workflow. Public and commercial uses are reviewed separately.
    public: str = "按条目核对许可与第三方例外"
    commercial: str = "按条目核对许可与第三方例外"
    url_host: str | None = None

    def definition(self) -> dict:
        return dict(name=self.name, adapter_type=self.adapter, feed_url=self.endpoint,
                    website_url=self.website, source_kind=self.kind, enabled=True,
                    license_url=self.license_url, usage_notes=self.attribution)

    def policy(self) -> dict:
        fields = ["external_id", "title", "original_title", "url", "canonical_url",
                  "published_at", "updated_at", "language", "source_category", "fetched_at", "content_hash"]
        if self.summary:
            fields += ["summary", "original_summary"]
        return dict(fields=fields, frequency=self.frequency, translate=True,
                    abstract_generation=False, model_analysis=False, public_display=self.public, commercial_use=self.commercial,
                    attribution=self.attribution, full_text=False, trust_level="publisher_channel")


GOVUK_GLOBAL = "https://www.gov.uk/api/search.json"
ARXIV_AI = "https://export.arxiv.org/api/query?search_query=cat%3Acs.AI&sortBy=submittedDate&sortOrder=descending&max_results=10"
GLOBAL_SOURCES = (
    GlobalSource(
        "GOV.UK · 政府公告", "govuk_global", GOVUK_GLOBAL, "https://www.gov.uk/government/news",
        "https://www.gov.uk/help/reuse-govuk-content", "government_release", "policy_regulation",
        "标注 GOV.UK 及原链接；OGL v3 适用内容须署名，排除第三方、徽标及其他例外。",
        frequency="工作日为主，按政策公告发布",
    ),
    GlobalSource(
        "美国联邦储备委员会 · 新闻稿", "global_rss", "https://www.federalreserve.gov/feeds/press_all.xml",
        "https://www.federalreserve.gov/", "https://www.federalreserve.gov/disclaimer.htm",
        "central_bank_release", "macroeconomics",
        "标注 Federal Reserve Board 与原链接；试点只保存标题和发布日期等索引元数据。",
        summary=False, frequency="按会议、监管与统计日历",
        public="待逐条核对，仅本机试点", commercial="待逐条审核",
    ),
    GlobalSource(
        "欧洲中央银行 · 新闻公告", "global_rss", "https://www.ecb.europa.eu/rss/press.html",
        "https://www.ecb.europa.eu/", "https://www.ecb.europa.eu/services/using-our-site/disclaimer/html/index.en.html",
        "central_bank_release", "macroeconomics",
        "注明 ECB 与原链接；注明机器译文。收费分发时另显示原站免费获取说明，第三方材料逐条核对。",
        summary=False, frequency="按政策会议及公告日历",
    ),
    GlobalSource(
        "美国劳工统计局 · 统计发布", "global_rss", "https://www.bls.gov/feed/bls_latest.rss",
        "https://www.bls.gov/", "https://www.bls.gov/bls/linksite.htm",
        "statistical_release", "macroeconomics",
        "注明 U.S. Bureau of Labor Statistics 与原链接；只使用 BLS 发布元数据，排除第三方材料。",
        frequency="按官方统计发布日历",
    ),
    GlobalSource(
        "Eurostat · 统计目录更新", "global_rss",
        "https://ec.europa.eu/eurostat/api/dissemination/catalogue/rss/en/statistics-update.rss",
        "https://ec.europa.eu/eurostat/", "https://ec.europa.eu/eurostat/help/copyright-notice",
        "dataset_update", "macroeconomics",
        "注明 Eurostat、原链接与数据版本，翻译另作说明；排除第三方内容。目录更新时间不等于统计观察期。",
        frequency="按目录更新批次",
    ),
    GlobalSource(
        "加拿大统计局 · 国际贸易", "global_rss", "https://www150.statcan.gc.ca/n1/rss/dai-quo/12-eng.atom",
        "https://www150.statcan.gc.ca/n1/dai-quo/index-eng.htm",
        "https://www.statcan.gc.ca/en/terms-conditions/open-licence-faq",
        "statistical_release", "macroeconomics",
        "注明 Statistics Canada、原链接与译文，适用 Statistics Canada Open Licence；排除例外材料。",
        frequency="按 The Daily 贸易主题发布", url_host="www.statcan.gc.ca",
    ),
    GlobalSource(
        "arXiv · 人工智能预印本", "global_rss", ARXIV_AI, "https://arxiv.org/",
        "https://info.arxiv.org/help/api/tou.html", "preprint", "ai",
        "注明 arXiv 与论文永久链接。只使用 CC0 描述性题录；不取摘要、PDF 或论文正文。预印本不代表同行评审。",
        summary=False, kind="research", frequency="工作日公告批次，单连接且请求间隔至少 3 秒",
        public="CC0 描述性题录", commercial="CC0 描述性题录，论文另审", url_host="arxiv.org",
    ),
)

BY_NAME = {entry.name: entry for entry in GLOBAL_SOURCES}
RSS_ENDPOINTS = {entry.endpoint: entry for entry in GLOBAL_SOURCES if entry.adapter == "global_rss"}


def catalog_source(source) -> GlobalSource | None:
    entry = BY_NAME.get(source.name)
    if entry and all(getattr(source, key) == value for key, value in entry.definition().items()
                     if key in {"adapter_type", "feed_url", "website_url", "source_kind"}):
        return entry
    return None


def catalog_article_url(entry: GlobalSource, value: str) -> bool:
    try:
        url = urlsplit(value)
        return ((url.scheme == "https" or (entry.kind == "research" and url.scheme == "http")) and url.hostname == (entry.url_host or urlsplit(entry.website).hostname)
                and url.port in (None, 443) and not url.username and not url.password and bool(url.path)
                and (entry.kind != "research" or url.path.startswith("/abs/")))
    except ValueError:
        return False
