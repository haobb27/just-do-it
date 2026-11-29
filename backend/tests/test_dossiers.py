import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from app.dossier_models import DossierArticle, NewsMatch
from app.models import NewsItem, Source
from app.services.dossier_facts import facts
from app.services.dossiers import grounded_zh, scan


def item(db, label, kind, title, summary, parent=None):
    site = f"https://{label}.example.invalid"
    source = db.scalar(select(Source).where(Source.name == label))
    if source is None:
        source = Source(name=label, source_kind=kind, feed_url=site + "/rss", website_url=site, usage_notes="Synthetic test evidence")
        db.add(source)
        db.flush()
    row = NewsItem(
        source_id=source.id, external_id=str(uuid.uuid4()), url=f"{site}/news/{uuid.uuid4()}",
        title=title, summary=summary, published_at=datetime(2026, 11, 6, tzinfo=timezone.utc),
        official_url=parent,
    )
    db.add(row)
    db.flush()
    return row


def candidate(db, a, b):
    left, right = sorted((a.id, b.id))
    return db.scalar(select(NewsMatch).where(NewsMatch.left_id == left, NewsMatch.right_id == right))


def review(client, match, **body):
    return client.post(f"/api/v1/dossiers/candidates/{match.id}/review", json=body)


def dossier(client, result):
    assert result.status_code == 200, result.text
    response = client.get("/api/v1/dossiers/" + result.json()["dossier_id"])
    assert response.status_code == 200, response.text
    return response.json()


def test_review_keeps_conflicting_claims_and_one_article_can_join_two_dossiers(db_session, client):
    headline = "Orchid Delta Quantum Consortium announces Aurora laboratory investment"
    original = item(db_session, "agency", "official", headline,
                    "Orchid Delta Quantum Consortium announces US$10 billion investment in Aurora laboratory.")
    media = item(db_session, "newspaper", "media", headline,
                 "Orchid Delta Quantum Consortium announces US$12 billion investment in Aurora laboratory.")
    independent = item(db_session, "analyst", "research", headline,
                       "Independent review: Orchid Delta Quantum Consortium announces US$12 billion investment in Aurora laboratory.")
    db_session.commit()
    first = scan(db_session, [original.id, media.id, independent.id])
    assert first["candidates"] == {"same_event": 3}
    assert scan(db_session, [original.id, media.id, independent.id])["inserted"] == 0
    ab = candidate(db_session, original, media)
    default = dossier(client, review(client, ab, decision="confirm", note="Same laboratory announcement; ownership basis checked",
                                    verified_media=[str(media.id)]))
    assert default["independent_origins"] == 2
    assert default["confidence"] == "disputed"
    assert not default["common"]
    conflict, = default["conflicts"]
    assert conflict["status"] == "unverified"
    assert {row["value"] for row in conflict["observations"]} == {"10000000000", "12000000000"}
    assert {row["url"] for row in conflict["observations"]} == {original.url, media.url}
    bc = candidate(db_session, media, independent)
    second = dossier(client, review(client, bc, decision="confirm", note="Research scope is tracked in a separate dossier",
                                   verified_media=[str(media.id)]))
    assert second["id"] != default["id"]
    assert len(second["common"]) == 1 and not second["conflicts"]
    assert len(list(db_session.scalars(select(DossierArticle).where(DossierArticle.news_id == media.id)))) == 2
    assert review(client, ab, decision="reject", note="Second decision unavailable").status_code == 409
    reading = client.get(f"/api/v1/news/{media.id}/reading")
    assert {d["id"] for d in reading.json()["event_dossiers"]["dossiers"]} == {default["id"], second["id"]}


def test_reposts_share_origin_and_related_actions_are_not_confirmable(db_session, client):
    a = item(db_session, "authority", "official", "Orchid Aurora Quantum laboratory investment approval",
             "Orchid Aurora Quantum laboratory investment approval for Delta consortium.")
    b = item(db_session, "editor", "publisher", "Orchid Aurora Quantum laboratory investment approval",
             a.summary, a.url)
    c = item(db_session, "review", "media", "Orchid Aurora Quantum laboratory introduces Delta consortium",
             "Orchid Aurora Quantum laboratory investment approval for Delta consortium.")
    db_session.commit()
    scan(db_session, [a.id, b.id, c.id])
    ab = candidate(db_session, a, b)
    assert ab.relation == "reprint"
    assert review(client, ab, decision="confirm", note="Claimed independent reporting",
                  verified_media=[str(b.id)]).status_code == 422
    entry = dossier(client, review(client, ab, decision="confirm", note="Canonical official URL is cited"))
    assert entry["independent_origins"] == 1
    assert {row["role"] for row in entry["sources"]} == {"official_original", "official_reprint"}
    ac = candidate(db_session, a, c)
    assert ac.relation == "related_event"
    assert review(client, ac, decision="confirm", note="Attempt to merge a related event").status_code == 409
    assert review(client, ac, decision="reject", note="A later development for the same project").status_code == 200


def test_generic_shared_entities_and_distinct_release_versions_are_not_same_event(db_session):
    a = item(db_session, "alpha", "official", "Orchid Delta Quantum Toolkit v5.22",
             "Orchid Delta Quantum Toolkit new graph optimization for matrix acceleration.")
    b = item(db_session, "beta", "publisher", "Orchid Delta Quantum Toolkit v5.23",
             "Orchid Delta Quantum Toolkit graph optimization extends matrix acceleration.")
    c = item(db_session, "beta", "publisher", "OpenAI unveils robotics technology",
             "An update from OpenAI.")
    d = item(db_session, "alpha", "official", "OpenAI announces policy",
             "An update from OpenAI.")
    db_session.commit()
    scan(db_session, [a.id, b.id, c.id, d.id])
    assert candidate(db_session, a, b).relation == "related_event"
    assert candidate(db_session, c, d) is None


def test_candidate_refuses_stale_source_even_before_rescan(db_session, client):
    title = "Orchid Aurora Quantum laboratory investment expansion"
    a = item(db_session, "orig", "official", title, "Orchid Aurora Quantum new laboratory investment expansion.")
    b = item(db_session, "second", "media", title, "Orchid Aurora Quantum new laboratory investment report.")
    db_session.commit()
    scan(db_session, [a.id, b.id])
    ab = candidate(db_session, a, b)
    assert ab and ab.relation == "same_event"
    b.title, b.summary = "Unrelated description", "No laboratory discussed."
    db_session.commit()
    stale = review(client, ab, decision="confirm", note="Material has changed since candidate")
    assert stale.json()["error"]["code"] == "NEWS_MATCH_STALE"
    assert scan(db_session, [a.id, b.id])["retired"] == 1
    assert client.get(f"/api/v1/news/{a.id}/reading").json()["event_dossiers"]["candidates"] == []


def test_title_projection_preserves_source_identifiers():
    assert grounded_zh("LVMH Media Division announces partnership", "拉脱维亚媒体局宣布开展合作") is None
    assert grounded_zh("LVMH Media Division announces partnership", "LVMH 媒体部门宣布开展合作")
    assert grounded_zh("原始简体中文题名", None) == "原始简体中文题名"


def test_fact_extractor_does_not_compare_ranges_estimates_or_bare_dollars():
    def observation(value):
        return next(fact for fact in facts({"title": value, "summary": ""}) if fact["metric"] == "investment")

    assert observation("Orchid investment reaches US$10 billion.")["value"] == "10000000000"
    assert observation("Orchid investment reaches €5.3 million.")["unit"] == "EUR"
    assert not observation("Orchid investment could reach up to US$10 billion.")["comparable"]
    assert not observation("Orchid investment reaches $10 billion.")["comparable"]
    assert not observation("Orchid investment grows from US$8 billion to US$10 billion.")["comparable"]
    values = list(facts({"title": "Orchid inflation reached −0.2%.", "summary": ""}))
    assert values[0]["value"] == "-0.2"


def test_reprint_chain_resolves_to_one_official_origin_after_later_review(db_session, client):
    title = "Orchid Delta Quantum Consortium announces Aurora laboratory investment"
    agency = item(db_session, "agency", "official", title,
                  "Orchid Delta Quantum Consortium announces US$10 billion investment in Aurora laboratory.")
    article = item(db_session, "agencywire", "media", title,
                    "Orchid Delta Quantum Consortium announces US$12 billion investment in Aurora laboratory.", agency.url)
    mirror = item(db_session, "mirror", "publisher", title,
                  "Reproduced statement announcing US$12 billion in Aurora laboratory.", article.url)
    independent = item(db_session, "analyst", "research", title,
                       "Independent assessment: Orchid Delta Quantum Consortium announces US$10 billion investment in Aurora laboratory.")
    db_session.commit()
    scan(db_session, [agency.id, article.id, mirror.id, independent.id])
    copied = dossier(client, review(client, candidate(db_session, article, mirror), decision="confirm",
                                     note="The mirror links to the wire's article"))
    assert copied["independent_origins"] == 0
    linked = dossier(client, review(client, candidate(db_session, agency, article), decision="confirm",
                                     dossier_id=copied["id"], note="The wire links to the original release"))
    mirrors = {row["news_id"]: row for row in linked["sources"]}
    assert linked["independent_origins"] == 1
    assert mirrors[str(mirror.id)]["reprint_of_id"] == str(article.id)
    assert mirrors[str(mirror.id)]["independence_group"] == mirrors[str(agency.id)]["independence_group"]
    final = dossier(client, review(client, candidate(db_session, agency, independent), decision="confirm",
                                    dossier_id=copied["id"], note="Independent material covers the same project"))
    assert final["independent_origins"] == 2
    assert len(final["common"]) == 1 and not final["conflicts"]


def test_matching_value_with_different_headlines_remains_a_partial_fact(db_session):
    a = item(db_session, "authority", "official", "Orchid Summit exhibition opens Monday",
             "Orchid Aurora Quantum Consortium reports laboratory investment of US$10 billion for local research.")
    b = item(db_session, "university", "research", "Technical assessment of lattice equipment",
             "Orchid Aurora Quantum Consortium laboratory investment of US$10 billion funds research equipment.")
    db_session.commit()
    scan(db_session, [a.id, b.id])
    match = candidate(db_session, a, b)
    assert match.relation == "shared_fact"
    assert match.signals["common_claims"][0]["value"] == "10000000000"
