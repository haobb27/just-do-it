from uuid import UUID

import pytest
from review_helpers import submit_decision
from sqlalchemy import func, select
from test_forecasts import RULE

from app.models import Evidence, Forecast, ImpactReview


@pytest.fixture
def case(client):
    event = client.post("/api/v1/demo").json()["event_id"]
    path = f"/api/v1/events/{event}"
    graph = client.get(path + "/impacts").json()
    impact = graph["impacts"][0]
    review = f"{path}/impacts/{impact['id']}/reviews"
    source = client.get(path).json()["news"]["source_id"]
    return path, review, {"source_id": source, "rule": RULE, "impact_id": impact["id"]}


def test_review_history_explicit_consent_and_invalidation(client, db_session, case):
    path, endpoint, payload = case
    forecast_count = db_session.scalar(select(func.count()).select_from(Forecast))
    before = client.get(endpoint).json()
    assert before["status"] == "PENDING_REVIEW" and before["version"] == 0
    confirm = dict(confirmed=False, expected_version=0, fingerprint=before["fingerprint"],
                   decision="SUPPORTED", reviewer="TEST_ONLY", reason="核对片段")
    assert client.post(endpoint, json=confirm).status_code == 422
    assert submit_decision(client, endpoint, "SUPPORTED").status_code == 201
    assert client.post(endpoint, json={**confirm, "confirmed": True}).status_code == 409
    graph = client.get(path + "/impacts").json()
    citation = next(i for i in graph["impacts"] if i["id"] == payload["impact_id"])["evidence_ids"][0]
    row = db_session.get(Evidence, UUID(citation))
    row.quote = row.quote[:-1]
    db_session.flush()
    stale = client.get(endpoint).json()
    assert stale["stale"] and stale["status"] == "PENDING_REVIEW" and stale["history"][0]["snapshot"] == before["snapshot"]
    assert client.post(path + "/forecasts", json=payload).json()["error"]["code"] == "insufficient_evidence"
    newer = submit_decision(client, endpoint, "INSUFFICIENT_EVIDENCE").json()
    assert newer["version"] == 2 and len(newer["history"]) == 2 and not newer["stale"]
    for state in ("PARTIALLY_SUPPORTED", "CONTRADICTED", "PENDING_REVIEW"):
        assert submit_decision(client, endpoint, state).json()["status"] == state
        assert client.post(path + "/forecasts", json=payload).status_code == 422
    assert db_session.scalar(select(func.count()).select_from(ImpactReview)) == 5
    assert db_session.scalar(select(func.count()).select_from(Forecast)) == forecast_count


def test_draft_publish_recheck_and_immutable_versions(client, case):
    path, endpoint, payload = case
    create = path + "/forecasts"
    assert client.post(create, json=payload).json()["error"]["code"] == "insufficient_evidence"
    draft = client.post(create, json={**payload, "intent": "draft"}).json()
    detail = create + "/" + draft["id"]
    assert draft["status"] == "draft" and not draft["versions"] and draft["probability"] is None
    assert client.post(detail + "/workflow/submit").json()["status"] == "pending_review"
    assert client.post(detail + "/workflow/publish").json()["error"]["code"] == "insufficient_evidence"
    assert not client.get(detail).json()["versions"]
    assert submit_decision(client, endpoint, "SUPPORTED").status_code == 201
    published = client.post(detail + "/workflow/publish").json()
    assert published["status"] == "open" and published["probability"] is None
    v1 = published["versions"][0]
    decision = v1["definition"]["admission"]["paths"][0]
    assert decision["versions"][payload["impact_id"]] == 1
    assert decision["snapshot"]["evidence"][0]["url"].startswith("https://")
    assert v1["estimate"]["status"] == "insufficient_evidence"
    assert client.post(detail + "/workflow/publish").status_code == 409
    assert submit_decision(client, endpoint, "CONTRADICTED").status_code == 201
    assert client.post(detail + "/versions", json={"expected_version":1, "note":"重新评估"}).status_code == 422
    assert client.get(detail).json()["versions"] == [v1]


@pytest.mark.parametrize("condition", [
    {"kind":"occurrence", "occurs":False}, {"kind":"timing", "effective_on":"2022-10-03"},
])
def test_block_unavailable_simulation_even_after_human_approval(client, case, condition):
    path, endpoint, payload = case
    assert submit_decision(client, endpoint, "SUPPORTED").status_code == 201
    change = client.get(path + "/impacts").json()["impacts"][0]["change_ids"][0]
    scenario = client.post(path + "/scenarios", json={"name":"历史情景", "change_id":change, "condition":condition}).json()
    result = client.post(path + "/forecasts", json={**payload, "scenario_id":scenario["id"]})
    assert result.status_code == 422 and result.json()["error"]["code"] == "insufficient_evidence"
