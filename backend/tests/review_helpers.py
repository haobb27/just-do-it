"""Explicit test-user decisions, persisted only in the rollback fixture."""
def submit_decision(client, path, decision):
    detail = client.get(path)
    assert detail.status_code == 200, detail.text
    state = detail.json()
    return client.post(path, json={
        "decision": decision, "confirmed": True, "expected_version": state["version"],
        "fingerprint": state["fingerprint"], "reviewer": "TEST_ONLY",
        "reason": "隔离库固定样例，显式模拟用户确认。",
    })


def approve_paths(client, event_path):
    for item in client.get(event_path + "/impacts").json()["impacts"]:
        if item["evidence_ids"]:
            response = submit_decision(client, f"{event_path}/impacts/{item['id']}/reviews", "SUPPORTED")
            assert response.status_code == 201, response.text
