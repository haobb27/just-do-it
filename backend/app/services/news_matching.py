"""Bounded, original-language candidate matching. Scores rank review work."""
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations
from urllib.parse import urlsplit

from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload

from app.models import NewsItem
from app.provenance_models import NewsDuplicate, NewsMaterialVersion
from app.services.provenance import canonical_url

RELEASE_TAG = re.compile(r"\b(?:v\d+\.\d+(?:\.\d+)*|\d+\.\d+(?:\.\d+)+)(?:-[a-z0-9]+)*\b", re.I)
DATASET_ID = re.compile(r"^[A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+(?=\s*-)")
VERSIONED_MODELS = (
    re.compile(r"\bgpt[- ]\d+(?:\.\d+)?\s+(?:astra|sol|luna)\b", re.I),
    re.compile(r"\bgemini\s+\d+(?:\.\d+)?\s+(?:hydrogen|neon|argon|carbon)\b", re.I),
    re.compile(r"\bgenie\s+\d+(?:\.\d+)?\b", re.I),
)
STOP = set("""
and are its the there they them than then very you your been both does have each much our out too who yes
about after also announce announces announcement another april august before between blog board
business can company could council data december did english february first for from govt
have how into january july june latest major march may more new news november october official
only openai policy press release releases report research says september should some state
statement that their these this through today under update updated updates using was week
were what when where which will with world would government federal european artificial intelligence
""".split())
WORDS = re.compile(r"[a-z][a-z0-9]+(?:[-.][a-z0-9]+)*|[\u3400-\u9fff]{2,}", re.I)
LINKS = re.compile(r"https?://[^\s<>\"']+", re.I)
ACTIONS = {
    "release": re.compile(r"\b(?:releases?|launch(?:es|ed)?|unveils?|introduces?)\b|发布|推出", re.I),
    "approval": re.compile(r"\b(?:approves?|authori[sz]es?|approval)\b|批准", re.I),
    "investment": re.compile(r"\b(?:invests?|investment|funding|raises)\b|投资|融资", re.I),
    "partnership": re.compile(r"\b(?:partnership|partners?|collaboration)\b|合作", re.I),
    "decision": re.compile(r"\b(?:decision|vote|rate cut|rates unchanged)\b|决定|降息|加息", re.I),
}


def terms(value: str) -> set[str]:
    result = set()
    for pair in WORDS.findall(value.casefold()):
        if "\u3400" <= pair[0] <= "\u9fff":
            result.update(pair[i:i + 2] for i in range(len(pair) - 1))
        elif len(pair) >= 3 and pair not in STOP:
            result.add(pair)
    return result


def host(value: str | None) -> str:
    try:
        return (urlsplit(value or "").hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def material_links(value: str) -> set[str]:
    return {url for match in LINKS.findall(value) if (url := canonical_url(match.rstrip(".,;:!?)]}")))}


@dataclass
class Article:
    news: NewsItem
    snapshot: dict
    heading: set[str]
    body: set[str]
    actions: set[str]
    url: str | None
    parent: str | None
    references: set[str]
    claim_keys: set[tuple[str, str, str, tuple[str, ...]]]


def load_articles(db, ids=None) -> list[Article]:
    from app.services.dossier_facts import facts

    query = select(NewsItem).where(NewsItem.is_demo.is_(False)).options(
        joinedload(NewsItem.source), joinedload(NewsItem.event),
    ).order_by(NewsItem.id)
    if ids is not None:
        query = query.where(NewsItem.id.in_(ids))
    else:
        query = query.limit(1501)
    rows = list(db.scalars(query))
    materials = {}
    for row in db.scalars(select(NewsMaterialVersion).where(
        NewsMaterialVersion.news_id.in_([news.id for news in rows]),
        NewsMaterialVersion.capture_kind == "feed",
    ).distinct(NewsMaterialVersion.news_id).order_by(NewsMaterialVersion.news_id, NewsMaterialVersion.sequence.desc())):
        materials[row.news_id] = row
    output = []
    for news in rows:
        version = materials.get(news.id)
        item = version.payload["material"] if version else {}
        title, summary = item.get("title", news.title), item.get("summary", news.summary)
        url = item.get("url") or news.url
        parent = item.get("publisher_url") or news.official_url
        references = material_links(summary)
        website = news.source.website_url
        direct = (news.source.source_kind == "official" and
                  (host(url) == host(website) or canonical_url(parent or "") == canonical_url(url)
                   and bool(parent) and bool(item.get("publisher"))))
        publication = item.get("published_at", news.published_at.isoformat() if news.published_at else None)
        snapshot = dict(
            title=title, summary=summary, url=url, published_at=publication, fetched_at=news.fetched_at.isoformat(),
            source_id=str(news.source_id), source=news.source.name, kind=news.source.source_kind,
            source_host=host(website), direct=direct, parent=canonical_url(parent or ""),
            material_id=str(version.id) if version else None,
        )
        if version and (editorial := version.payload.get("editorial_reference")):
            snapshot["publication_precision"] = editorial["publication_precision"]
        output.append(Article(
            news, snapshot, terms(title), terms(summary),
            {name for name, pattern in ACTIONS.items() if pattern.search(title)},
            canonical_url(url), canonical_url(parent or ""), references,
            {(claim["metric"], claim["unit"], claim["value"], tuple(claim["periods"]))
             for claim in facts(snapshot) if claim["comparable"]},
        ))
    return output


def links_evidence(left: Article, right: Article, reasons: set[str]) -> tuple[bool, bool]:
    same_origin = bool(left.url and left.url == right.url or "same_original_url" in reasons)
    explicit = bool(
        left.parent and left.parent == right.url and left.url != right.url
        or right.parent and right.parent == left.url and right.url != left.url
        or left.parent and left.parent == right.parent and left.url != right.url
    )
    identical_copy = (len(left.body) >= 12 and left.snapshot["summary"] == right.snapshot["summary"]
                      and (left.heading == right.heading or "possible_same_content" in reasons))
    cites = bool((left.url and left.url in right.references) or (right.url and right.url in left.references))
    return same_origin or explicit or identical_copy, cites


def title_identity(title):
    tokens = title.casefold()
    if "gemini" in tokens and "mac" in tokens and re.search(r"computer use|use your mac|automate mac|control your mac", tokens):
        return "desktop_control", {"gemini mac computer use"}
    if re.search(r"\bgoogle(?:'s)?\b.*\bsearch upgrade\b", tokens):
        return "search_deployment", {"google search upgrade"}
    scope = "api_deployment" if re.search(r"\b(?:api|sdk)\b", tokens) else (
        "product_deployment" if "project genie" in tokens else "model_release"
    )
    names = {re.sub(r"[-\s]+", " ", match[0].casefold()) for pattern in VERSIONED_MODELS for match in pattern.finditer(title)}
    if re.search(r"\bfable\b", tokens) and re.search(r"\bmythos\b", tokens):
        edition = re.findall(r"\b(?:fable|mythos)\s+(\d+(?:\.\d+)?)", tokens)
        names.add("claude fable and mythos")
        names.update(f"claude edition {part}" for part in edition)
    return scope, names


def metadata_signal(left: Article, right: Article, gap, different_origin):
    if gap is None or gap > 1.5 or (left.body and right.body):
        return None
    scope_a, names_a = title_identity(left.snapshot["title"])
    scope_b, names_b = title_identity(right.snapshot["title"])
    common = names_a & names_b
    editions_a = {name for name in names_a if name.startswith("claude edition ")}
    editions_b = {name for name in names_b if name.startswith("claude edition ")}
    if scope_a != scope_b or not common or (editions_a and editions_b and editions_a.isdisjoint(editions_b)):
        return None
    kinds = {left.snapshot["kind"], right.snapshot["kind"]}
    if different_origin and kinds <= {"official", "media", "publisher"} and kinds & {"media", "publisher"}:
        return "same_event", sorted(common), scope_a
    locations = [urlsplit(article.snapshot["url"]).path.startswith("/intl/") for article in (left, right)]
    if not different_origin and kinds == {"official"} and sum(locations) == 1 and left.url != right.url:
        # Localization is a reviewable lineage hint, not independent evidence.
        return "reprint", sorted(common), scope_a
    return None


def classify(left: Article, right: Article, common: set[str], reasons: set[str]) -> tuple[str, int, dict] | None:
    repost, cites = links_evidence(left, right, reasons)
    title = left.heading & right.heading & common
    shared = (left.heading | left.body) & (right.heading | right.body) & common
    body = left.body & right.body & common
    heading_union = (left.heading | right.heading) & common
    lexical = len(title) / max(1, len(heading_union))
    date_a, date_b = left.news.published_at, right.news.published_at
    gap = abs((date_a - date_b).total_seconds()) / 86400 if date_a and date_b else None
    close = gap is not None and gap <= 14
    actions = left.actions & right.actions
    different_action = bool(left.actions and right.actions and not actions)
    tags = [set(RELEASE_TAG.findall(article.snapshot["title"])) for article in (left, right)]
    catalog_ids = [DATASET_ID.match(article.snapshot["title"]) for article in (left, right)]
    distinct_version = all(tags) and tags[0].isdisjoint(tags[1])
    distinct_dataset = all(catalog_ids) and catalog_ids[0].group() != catalog_ids[1].group()
    different_origin = (left.news.source_id != right.news.source_id
                        and left.snapshot["source_host"] != right.snapshot["source_host"])
    metadata = None if distinct_version or distinct_dataset else metadata_signal(left, right, gap, different_origin)
    if repost:
        relation, score = "reprint", 100
    elif metadata:
        relation, score = metadata[0], 78
    elif different_origin and not (distinct_version or distinct_dataset or different_action) and (close or cites) and (
        len(title) >= 3 and lexical >= .55 and (len(body) >= 2 or actions or cites)
        or cites and len(shared) >= 3 and len(title) >= 2
    ):
        relation, score = "same_event", min(98, 65 + round(25 * lexical) + min(8, len(body)))
    elif len(body) >= 5 and (close or cites) and left.claim_keys & right.claim_keys:
        relation, score = "shared_fact", min(60, 36 + len(body))
    elif close and (len(shared) >= 5 and len(title) >= 2 or len(body) >= 7):
        relation, score = "related_event", min(64, 40 + len(title) * 3)
    else:
        return None
    return relation, score, dict(
        algorithm="lexical-v4", distinct_version=distinct_version, distinct_dataset=distinct_dataset,
        metadata_identity=metadata[1] if metadata else [], metadata_scope=metadata[2] if metadata else None,
        common_claims=[dict(metric=metric, unit=unit, value=value, periods=list(periods))
                       for metric, unit, value, periods in sorted(left.claim_keys & right.claim_keys)[:10]], heading_terms=sorted(title)[:20], summary_terms=sorted(body)[:20],
        shared_actions=sorted(actions), different_action=different_action, publication_gap_days=round(gap, 2) if gap is not None else None,
        verified_reprint_signal=repost, explicit_citation=cites, prior_duplicate_reasons=sorted(reasons),
        left=left.snapshot, right=right.snapshot,
    )


def discover_pairs(db, articles):
    frequencies = Counter(term for article in articles for term in article.heading | article.body)
    useful = {term for term, frequency in frequencies.items() if 1 < frequency <= max(4, len(articles) * .15)}
    buckets = defaultdict(set)
    by_id = {article.news.id: article for article in articles}
    for article in articles:
        for term in (article.heading | article.body) & useful:
            buckets["term", term].add(article.news.id)
        for url in {article.url, article.parent, *article.references} - {None}:
            buckets["url", url].add(article.news.id)
        scope, titles = title_identity(article.snapshot["title"])
        for title in titles:
            buckets[scope, title].add(article.news.id)
    pairs = {pair for bucket in buckets.values() for pair in combinations(sorted(bucket), 2)}
    duplicates = defaultdict(set)
    for entry in db.scalars(select(NewsDuplicate).where(or_(
        NewsDuplicate.left_id.in_(by_id), NewsDuplicate.right_id.in_(by_id),
    ))):
        if entry.left_id in by_id and entry.right_id in by_id:
            duplicates[entry.left_id, entry.right_id].add(entry.reason)
    for left, right in sorted(pairs | duplicates.keys()):
        match = classify(by_id[left], by_id[right], useful, duplicates[left, right])
        if match:
            yield left, right, match
