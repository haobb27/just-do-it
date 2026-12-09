import hashlib

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.adapters.sources import GDELT_DOC_URL, GOVUK_SEARCH_URL
from app.database import session_scope
from app.global_sources import ALL_CATALOG_SOURCES
from app.models import Event, NewsItem, Source
from app.release_catalog import GOOGLE_GENAI, TRANSFORMERS
from app.schemas import AnalysisOutput
from app.services.analysis import persist_event

GITHUB_TERMS = "https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#h-api-terms"

SOURCE_DEFINITIONS = [
    *(
        {
            "name": project.label,
            "adapter_type": "github_releases",
            "feed_url": project.api,
            "website_url": project.page,
            "source_kind": "official",
            "enabled": True,
            "license_url": GITHUB_TERMS,
            "usage_notes": "Publisher's official GitHub release metadata only: tag, published timestamp and link. "
            "No release notes or assets are copied. GitHub REST API Terms apply.",
        }
        for project in (GOOGLE_GENAI, TRANSFORMERS)
    ),
    {
        "name": "GDELT DOC（可选）",
        "adapter_type": "gdelt_doc",
        "feed_url": GDELT_DOC_URL,
        "website_url": "https://www.gdeltproject.org/",
        "source_kind": "aggregator",
        "enabled": True,
        "license_url": "https://www.gdeltproject.org/about.html#termsofuse",
        "usage_notes": "GDELT Project index, explicit source selection only. Titles and original links; "
        "publisher rights govern original content. A result is third-party reporting.",
    },
    {
        "name": "Hugging Face Transformers 官方发布档案",
        "adapter_type": "release_archive",
        "feed_url": "",
        "website_url": TRANSFORMERS.api,
        "source_kind": "official",
        "enabled": False,
        "license_url": GITHUB_TERMS,
        "usage_notes": "Historical dataset source, GitHub official release metadata only.",
    },
    {
        "name": "OpenAI News",
        "adapter_type": "rss",
        "feed_url": "https://openai.com/news/rss.xml",
        "website_url": "https://openai.com",
        "source_kind": "official",
        "enabled": True,
        "usage_notes": "Official RSS metadata. Store only titles and excerpts up to 600 characters with attribution and original links. No full-text republication. Review publisher terms before public/commercial use. Official claims are not independently verified facts.",
    },
    {
        "name": "Hugging Face Blog",
        "adapter_type": "rss",
        "feed_url": "https://huggingface.co/blog/feed.xml",
        "website_url": "https://huggingface.co",
        "source_kind": "publisher",
        "enabled": True,
        "usage_notes": "Publisher/community blog RSS; authorship varies and is not automatically official. Metadata/excerpts only, no full-text storage. Review individual post and publisher rights before public/commercial redistribution.",
    },
    {
        "name": "Google AI Blog",
        "adapter_type": "rss",
        "feed_url": "https://blog.google/technology/ai/rss/",
        "website_url": "https://blog.google/technology/ai/",
        "source_kind": "official",
        "enabled": True,
        "usage_notes": "Google AI official blog RSS metadata and short excerpt with attribution and original link.",
    },
    {
        "name": "Google DeepMind Blog",
        "adapter_type": "rss",
        "feed_url": "https://deepmind.google/blog/rss.xml",
        "website_url": "https://deepmind.google/blog/",
        "source_kind": "official",
        "enabled": True,
        "usage_notes": "Google DeepMind official blog RSS metadata with attribution and original link.",
    },
    {
        "name": "NVIDIA Blog",
        "adapter_type": "rss",
        "feed_url": "https://blogs.nvidia.com/feed/",
        "website_url": "https://blogs.nvidia.com/",
        "source_kind": "official",
        "enabled": True,
        "usage_notes": "NVIDIA official blog RSS metadata and short excerpt with attribution and original link.",
    },
    {
        "name": "AWS Machine Learning Blog",
        "adapter_type": "rss",
        "feed_url": "https://aws.amazon.com/blogs/machine-learning/feed/",
        "website_url": "https://aws.amazon.com/blogs/machine-learning/",
        "source_kind": "official",
        "enabled": True,
        "usage_notes": "AWS official Machine Learning blog RSS metadata and short excerpt with attribution.",
    },
    {
        "name": "TechCrunch AI",
        "adapter_type": "rss",
        "feed_url": "https://techcrunch.com/category/artificial-intelligence/feed/",
        "website_url": "https://techcrunch.com/category/artificial-intelligence/",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "TechCrunch AI direct RSS metadata and short excerpt with attribution and original link.",
    },
    {
        "name": "The Verge AI",
        "adapter_type": "rss",
        "feed_url": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
        "website_url": "https://www.theverge.com/ai-artificial-intelligence",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "The Verge AI direct Atom feed metadata and short excerpt with attribution and original link.",
    },
    {
        "name": "The Decoder",
        "adapter_type": "rss",
        "feed_url": "https://the-decoder.com/feed/",
        "website_url": "https://the-decoder.com/",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "The Decoder direct AI journalism RSS metadata and short excerpt with attribution.",
    },
    {
        "name": "MIT Technology Review AI",
        "adapter_type": "rss",
        "feed_url": "https://www.technologyreview.com/topic/artificial-intelligence/feed",
        "website_url": "https://www.technologyreview.com/topic/artificial-intelligence/",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "MIT Technology Review AI direct RSS metadata and short excerpt with attribution.",
    },
    {
        "name": "量子位 QbitAI",
        "adapter_type": "rss",
        "feed_url": "https://www.qbitai.com/feed",
        "website_url": "https://www.qbitai.com/",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "量子位一手中文 AI 科技媒体 RSS 题录与短摘，保留来源署名与原文链接。",
    },
    # Global Macroeconomics & Finance
    {
        "name": "CNBC Economy",
        "adapter_type": "rss",
        "feed_url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258",
        "website_url": "https://www.cnbc.com/economy/",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "CNBC Economy global macroeconomic RSS metadata and excerpt with attribution.",
    },
    {
        "name": "CNBC Finance",
        "adapter_type": "rss",
        "feed_url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664",
        "website_url": "https://www.cnbc.com/finance/",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "CNBC Finance global banking and markets RSS metadata and excerpt with attribution.",
    },
    {
        "name": "Financial Times",
        "adapter_type": "rss",
        "feed_url": "https://www.ft.com/rss/home",
        "website_url": "https://www.ft.com/",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "Financial Times global business and markets headline RSS metadata with attribution.",
    },
    {
        "name": "BIS 国际清算银行",
        "adapter_type": "rss",
        "feed_url": "https://www.bis.org/doclist/all_pressrels.rss",
        "website_url": "https://www.bis.org/",
        "source_kind": "official",
        "enabled": True,
        "usage_notes": "Bank for International Settlements official central-bank press releases RSS with attribution.",
    },
    {
        "name": "BBC Business",
        "adapter_type": "rss",
        "feed_url": "https://feeds.bbci.co.uk/news/business/rss.xml",
        "website_url": "https://www.bbc.com/news/business",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "BBC Business global economy and corporate news RSS metadata with attribution.",
    },
    # Global Geopolitics & International Affairs
    {
        "name": "BBC World News",
        "adapter_type": "rss",
        "feed_url": "https://feeds.bbci.co.uk/news/world/rss.xml",
        "website_url": "https://www.bbc.com/news/world",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "BBC World international affairs and geopolitics RSS metadata with attribution.",
    },
    {
        "name": "UN News 联合国新闻",
        "adapter_type": "rss",
        "feed_url": "https://news.un.org/feed/subscribe/en/news/all/rss.xml",
        "website_url": "https://news.un.org/",
        "source_kind": "official",
        "enabled": True,
        "usage_notes": "United Nations official international news RSS metadata with attribution.",
    },
    {
        "name": "The Guardian World",
        "adapter_type": "rss",
        "feed_url": "https://www.theguardian.com/world/rss",
        "website_url": "https://www.theguardian.com/world",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "The Guardian World international geopolitics and policy RSS metadata with attribution.",
    },
    {
        "name": "Al Jazeera World",
        "adapter_type": "rss",
        "feed_url": "https://www.aljazeera.com/xml/rss/all.xml",
        "website_url": "https://www.aljazeera.com/",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "Al Jazeera global and Middle East geopolitics RSS metadata with attribution.",
    },
    # Energy, Climate & Semiconductors
    {
        "name": "Carbon Brief",
        "adapter_type": "rss",
        "feed_url": "https://www.carbonbrief.org/feed/",
        "website_url": "https://www.carbonbrief.org/",
        "source_kind": "research",
        "enabled": True,
        "usage_notes": "Carbon Brief global energy transition and climate policy RSS metadata with attribution.",
    },
    {
        "name": "Canary Media",
        "adapter_type": "rss",
        "feed_url": "https://www.canarymedia.com/rss.rss",
        "website_url": "https://www.canarymedia.com/",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "Canary Media clean energy, grid, and power infrastructure RSS metadata with attribution.",
    },
    {
        "name": "Semiconductor Engineering",
        "adapter_type": "rss",
        "feed_url": "https://semiengineering.com/feed/",
        "website_url": "https://semiengineering.com/",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "Semiconductor Engineering chip architecture and supply-chain RSS metadata with attribution.",
    },
    {
        "name": "EE Times",
        "adapter_type": "rss",
        "feed_url": "https://www.eetimes.com/feed/",
        "website_url": "https://www.eetimes.com/",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "EE Times global semiconductor, hardware, and edge-AI engineering RSS metadata with attribution.",
    },
    {
        "name": "OilPrice",
        "adapter_type": "rss",
        "feed_url": "https://oilprice.com/rss/main",
        "website_url": "https://oilprice.com/",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "OilPrice global oil, natural gas, energy geopolitics and grid RSS metadata with attribution.",
    },
    {
        "name": "少数派 sspai",
        "adapter_type": "rss",
        "feed_url": "https://sspai.com/feed",
        "website_url": "https://sspai.com/",
        "source_kind": "media",
        "enabled": True,
        "usage_notes": "少数派中文科技与数字效率一手 RSS 题录与短摘，保留来源署名与原文链接。",
    },
    {
        "name": "GOV.UK AI / DSIT",
        "adapter_type": "govuk_search",
        "feed_url": GOVUK_SEARCH_URL,
        "website_url": "https://www.gov.uk/government/organisations/department-for-science-innovation-and-technology",
        "source_kind": "official",
        "enabled": True,
        "license_url": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/",
        "usage_notes": "Contains public sector information licensed under the Open Government Licence v3.0. "
        "DSIT search metadata and attribution only. Third-party rights and other OGL exclusions apply.",
    },
    {
        "name": "vLLM 官方发布档案",
        "adapter_type": "release_archive",
        "feed_url": "",
        "website_url": "https://api.github.com/repos/vllm-project/vllm/releases",
        "source_kind": "official",
        "enabled": False,
        "license_url": "https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#h-api-terms",
        "usage_notes": "Historical archive only. Public release IDs, tags, timestamps and links; no release bodies.",
    },
]

SOURCE_DOMAIN_MAP: dict[str, str] = {
    "CNBC Economy": "macroeconomics",
    "CNBC Finance": "finance",
    "Financial Times": "finance",
    "BIS 国际清算银行": "macroeconomics",
    "BBC Business": "finance",
    "BBC World News": "geopolitics",
    "UN News 联合国新闻": "international_politics",
    "The Guardian World": "geopolitics",
    "Al Jazeera World": "geopolitics",
    "Carbon Brief": "energy_climate",
    "Canary Media": "energy_climate",
    "OilPrice": "energy_climate",
    "Semiconductor Engineering": "technology_policy",
    "EE Times": "technology_policy",
    "少数派 sspai": "ai",
}


def seed_sources(db: Session):
    for values in [*SOURCE_DEFINITIONS, *(entry.definition() for entry in ALL_CATALOG_SOURCES)]:
        db.execute(insert(Source).values(**values).on_conflict_do_nothing(index_elements=[Source.name]))
    db.commit()


def seed_demo(db: Session) -> Event:
    db.execute(text("SELECT pg_advisory_xact_lock(710014)"))
    existing = db.scalar(select(Event).where(Event.is_demo.is_(True)))
    if existing:
        return existing
    source = Source(
        name="FutureLens 自编演示资料",
        adapter_type="demo",
        feed_url="",
        website_url="https://example.invalid",
        source_kind="demo",
        usage_notes="项目自编的虚构示例，仅演示界面与数据结构，不是真实资讯或模型输出。",
        enabled=False,
    )
    db.add(source)
    db.flush()
    news = NewsItem(
        source_id=source.id,
        source=source,
        external_id=hashlib.sha256(b"futurelens-demo-v1").hexdigest(),
        title="[演示] 虚构团队准备开放模型评测工具",
        summary="这是一条由 FutureLens 自编的虚构测试资料：示例实验室计划向开发者开放模型评测工具。尚未提供实际开放日期、性能数据或使用条款。",
        url="https://example.invalid/futurelens-demo",
        published_at=None,
        domain="ai",
        is_demo=True,
    )
    db.add(news)
    db.flush()
    output = AnalysisOutput(
        summary="演示情景：虚构团队准备开放评测工具；本页仅说明证据与推断如何分开，不代表实际事件。",
        summary_kind="assumption",
        entities=[
            {"name": "示例实验室（虚构）", "entity_type": "organization"},
            {"name": "模型评测工具（虚构）", "entity_type": "product"},
        ],
        changes=[
            {
                "description": "在虚构情景中，评测工具由内部使用转向计划开放。",
                "kind": "assumption",
                "evidence_indices": [0],
            }
        ],
        evidence=[{"quote": "示例实验室计划向开发者开放模型评测工具", "url": news.url, "kind": "assumption"}],
        impacts=[
            {
                "target": "开发者评测流程",
                "description": "假如工具真正开放且结果可复现，可能降低重复搭建评测流程的成本。",
                "kind": "inference",
                "direction": "positive",
                "evidence_indices": [0],
            }
        ],
        uncertainties=[
            "本资料是自编演示，不是外部资讯，也不是模型分析。",
            "尚无发布日期、性能数据、授权条款或独立验证，不能据此作出预测。",
        ],
    )
    event = persist_event(db, news, output, provider=None, model_name=None, demo=True)
    db.commit()
    db.refresh(event)
    return event


if __name__ == "__main__":
    with session_scope() as db:
        seed_sources(db)
    print("Configured data sources initialized; no news or model output was fabricated.")
