"""Extract bounded, traceable claims from source quotations."""
import re
from collections import defaultdict
from decimal import Decimal

from app.services.news_matching import terms

NUMBER = r"[+−-]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
SCALE = {"k": 1000, "thousand": 1000, "m": 10**6, "million": 10**6, "bn": 10**9, "billion": 10**9,
         "trillion": 10**12, "万": 10**4, "亿": 10**8}
CURRENCY = {"$": "USD", "US$": "USD", "USD": "USD", "£": "GBP", "GBP": "GBP", "€": "EUR", "EUR": "EUR",
            "美元": "USD", "英镑": "GBP", "欧元": "EUR", "人民币": "CNY", "CNY": "CNY"}
MONEY = re.compile(
    rf"(?:(?P<before>US\$|USD|GBP|EUR|CNY|[$£€])\s*)?(?P<value>{NUMBER})\s*"
    rf"(?P<scale>billion|trillion|million|thousand|bn|[km万亿])?(?!(?:[A-Za-z0-9]|\.\d))\s*"
    rf"(?P<after>USD|GBP|EUR|CNY|美元|英镑|欧元|人民币)?", re.I,
)
PERCENT = re.compile(rf"(?P<value>{NUMBER})\s*(?:%|percent\b|％)", re.I)
METRICS = {
    "investment": r"\b(?:investments?|invest(?:s|ed|ing)?)\b|投资",
    "funding": r"\b(?:funding|financing|raises?)\b|融资|拨款",
    "inflation_rate": r"\b(?:inflation|consumer price index)\b|通胀",
    "interest_rate": r"\b(?:interest rate|policy rate|deposit facility rate)\b|利率",
    "accuracy": r"\b(?:accuracy|pass rate)\b|准确率|通过率",
}
QUALIFIED = re.compile(
    r"\b(?:up to|at least|at most|around|about|approximately|more than|less than|between|from|by|"
    r"combined|annualised|annualized|month-on-month|year-on-year|per year|percent(?:age)? points|not|could|might)\b"
    r"|超过|至少|最多|约|合计|同比|环比|百分点|预计|可能|未", re.I,
)
DATE = re.compile(r"\b20\d{2}-\d\d-\d\d\b")
PERIOD = re.compile(r"\b(?:20\d{2}|Q[1-4]|January|February|March|April|May|June|July|August|September|October|November|December)\b", re.I)
SENTENCE = re.compile(r"[\r\n]+|(?<=[.!?。！？])\s+(?=[A-Z\u3400-\u9fff])")
ATTRIBUTION = re.compile(r"\b(?:said|stated|announces?|confirmed|according to)\b|表示|宣布", re.I)
ACTOR = re.compile(r"^(?P<name>(?:The )?[A-Z][\w.-]*(?: [A-Z][\w.-]*){0,5}) "
                   r"(?:announced|approved|launched|released|adopted|signed|introduced|announces|approves|launches|signs)\b")
DATING = re.compile(r"\b(?:announced|approved|launched|released|adopted|signed|introduced)\b[^.;!?]{0,120}\bon (20\d{2}-\d{2}-\d{2})\b", re.I)
CHANGE = re.compile(r"\b(?:launched|approved|introduced|released|adopted|revised|raised|reduced)\b|发布|批准|通过|调整", re.I)


def facts(snapshot):
    seen = set()
    sources = [snapshot["title"], *SENTENCE.split(snapshot["summary"])]
    for quote in sources:
        quote = quote.strip()
        if not 6 <= len(quote) <= 600 or quote in seen:
            continue
        seen.add(quote)
        qualifier = bool(QUALIFIED.search(quote))
        periods = sorted(set(m.group().casefold() for m in PERIOD.finditer(quote)))
        for metric, pattern in METRICS.items():
            if not re.search(pattern, quote, re.I):
                continue
            matches = MONEY.finditer(quote) if metric in ("investment", "funding") else PERCENT.finditer(quote)
            values = []
            for match in matches:
                unit = "percent"
                multiplier = 1
                if metric in ("investment", "funding"):
                    currency = match["before"] or match["after"]
                    if not currency:
                        continue
                    unit = CURRENCY[currency.upper()]
                    multiplier = SCALE.get((match["scale"] or "").lower(), 1)
                number = Decimal(match["value"].replace(",", "").replace("−", "-")) * multiplier
                # A bare dollar sign does not establish USD in every channel.
                ambiguous_currency = metric in ("investment", "funding") and currency == "$"
                values.append((unit if not ambiguous_currency else "dollar_unspecified", format(number.normalize(), "f")))
            for unit, value in values:
                yield dict(metric=metric, unit=unit, value=value, quote=quote, periods=periods,
                           comparable=not qualifier and len(values) == 1 and unit != "dollar_unspecified")
        actor = ACTOR.search(quote)
        if actor:
            yield dict(metric="reported_actor", unit="", value=actor["name"], quote=quote, periods=[], comparable=False)
        when = DATING.search(quote)
        if when and not qualifier:
            yield dict(metric="occurrence_date", unit="date", value=when[1], quote=quote, periods=[], comparable=True)
        if CHANGE.search(quote):
            yield dict(metric="reported_change", unit="", value=quote, quote=quote, periods=periods, comparable=False)
            for when in DATE.findall(quote):
                yield dict(metric="reported_date", unit="", value=when, quote=quote, periods=periods, comparable=False)
        if ATTRIBUTION.search(quote):
            yield dict(metric="attributed_statement", unit="", value=quote, quote=quote, periods=periods, comparable=False)


def compare(articles):
    claims = []
    for article in articles:
        for fact in article.snapshot["facts"]:
            claims.append(dict(
                **fact, news_id=str(article.news_id), source=article.snapshot["source"], url=article.snapshot["url"],
                material_id=article.snapshot["material_id"], origin=article.origin, role=article.role,
            ))
    groups = defaultdict(list)
    for claim in claims:
        if claim["comparable"] and claim["origin"] and claim["role"] not in {"official_reprint", "media_reprint"}:
            groups[claim["metric"], claim["unit"], tuple(claim["periods"])].append(claim)
    common, conflicts = [], []
    for key, observations in groups.items():
        pairs = {}
        for obs in observations:
            pairs.setdefault((obs["origin"], obs["value"]), obs)
        distinct = list(pairs.values())
        if len({obs["origin"] for obs in distinct}) < 2:
            continue
        values = {obs["value"] for obs in distinct}
        # Shared context avoids comparing unrelated projects, figures or projects with similar metric names.
        comparable = set.intersection(*(terms(obs["quote"]) for obs in distinct))
        if len(comparable - {"investment", "invest", "funding", "usd", "billion", "million", "rate", "inflation"}) < 2:
            continue
        row = dict(metric=key[0], unit=key[1], observations=distinct)
        if len(values) == 1:
            common.append(dict(**row, status="consistent_reports"))
        else:
            conflicts.append(dict(**row, status="unverified",
                                  explanation="请核对项目范围、计价与统计期，以及承诺额和实际金额的区别。"))
    return {"observations": claims, "common": common, "conflicts": conflicts}
