from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app import config, database
from app.models import Scenario


@pytest.fixture
def isolated_engine(pg_engine):
    # Concurrent requests need committed rows and separate connections. Use a fresh,
    # uniquely named schema inside the guarded regression database for these tests.
    schema = "test_m3_history_" + uuid4().hex
    with pg_engine.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(pg_engine.url.update_query_dict({"options": "-csearch_path=" + schema}))
    try:
        yield engine
    finally:
        engine.dispose()
        with pg_engine.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))


@pytest.fixture
def history_api(isolated_engine, api_app, settings, monkeypatch):
    backend = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "migrations"))
    db_url = isolated_engine.url.render_as_string(hide_password=False)
    monkeypatch.setattr(config, "get_settings", lambda: settings.model_copy(update={"database_url": db_url}))

    def provide_session():
        with Session(isolated_engine) as session:
            yield session

    monkeypatch.setitem(api_app.dependency_overrides, database.get_db, provide_session)
    with TestClient(api_app) as client:
        client.auth = (settings.demo_access_username, settings.demo_access_password.get_secret_value())
        yield client, cfg


@pytest.mark.parametrize("multiple", [False, True])
def test_version_history_lifecycle_and_concurrent_saves(history_api, isolated_engine, multiple):
    client, cfg = history_api
    command.upgrade(cfg, "0019")
    command.downgrade(cfg, "0018")  # Empty history only.
    event_id = client.post("/api/v1/demo").json()["event_id"]
    base = f"/api/v1/events/{event_id}"
    change = client.get(base + "/impacts").json()["changes"][0]["id"]
    with Session(isolated_engine) as session:
        old = Scenario(event_id=UUID(event_id), name="legacy", revision=7, status="archived", assumptions="old")
        session.add(old)
        session.flush()
        old_id = old.id
        session.commit()
    command.upgrade(cfg, "0019")
    with pytest.raises(DBAPIError, match="discard scenario history"):
        command.downgrade(cfg, "0018")
    legacy = f"/api/v1/scenarios/{old_id}/versions"
    assert [r["revision"] for r in client.get(legacy).json()] == [7]
    imported = client.get(legacy + "/7").json()
    assert imported["snapshot_origin"] == "migration" and imported["branch_status"] == "archived"
    assert imported["rules_version"] is None and imported["evidence_snapshot"] is None
    assert client.get(legacy + "/1").status_code == 404

    create = {"name": "起点", "change_id": change, "condition": {"kind": "occurrence", "occurs": False}}
    a, b = [client.post(base + "/scenarios", json=create).json()["id"] for _ in range(2)]
    history = f"/api/v1/scenarios/{a}/versions"
    other = f"/api/v1/scenarios/{b}/versions"
    branch = base + "/scenarios/" + a
    one = client.get(history + "/1").json()
    other_one = client.get(other + "/1").json()
    initial = client.get(branch).json()
    assert one["snapshot_origin"] == "created" and one["revision"] == 1
    assert one["baseline_snapshot"] == initial["baseline"] and one["result_snapshot"] == initial["result"]
    assert one["evidence_snapshot"] == initial["baseline"]["graph"]["evidence"]

    # Both requests reach the row lock with the same expected revision, using
    # independent DB sessions. PostgreSQL releases the loser after the winner commits.
    barrier = Barrier(2, timeout=10)

    def meet_at_lock(conn, cursor, statement, parameters, context, executemany):
        if "FOR UPDATE OF scenarios" in statement:
            barrier.wait()

    def edit(name):
        yes = {"kind": "occurrence", "occurs": True}
        updates = {"conditions": [{"change_id": change, "condition": yes},
                                  {"change_id": change, "condition": {"kind": "timing", "effective_on": "2030-01-01"}}]
                   } if multiple else {"condition": yes}
        return client.patch(branch, json={"expected_revision": 1, "name": name, **updates})

    event.listen(isolated_engine, "before_cursor_execute", meet_at_lock)
    try:
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(edit, ["方案甲", "方案乙"]))
    finally:
        event.remove(isolated_engine, "before_cursor_execute", meet_at_lock)
    assert sorted(r.status_code for r in responses) == [200, 409]
    two = client.get(history + "/2").json()
    assert two["scenario_name"] == next(r.json()["name"] for r in responses if r.status_code == 200)
    assert two["conditions_snapshot"][0]["modified_value"]["occurs"]
    assert two["result_snapshot"] != one["result_snapshot"]
    assert client.get(other + "/2").status_code == 404 and client.get(other + "/1").json() == other_one

    # Force a real PostgreSQL insertion failure after the branch edit is prepared.
    with isolated_engine.begin() as connection:
        connection.execute(text("ALTER TABLE scenario_versions ADD CHECK (snapshot_origin <> 'edited') NOT VALID"))
    before = client.get(branch).json()
    updates = {"conditions": [{"change_id": change, "condition": create["condition"]}]} if multiple else {"condition": create["condition"]}
    failed = client.patch(branch, json={"name": "失败回滚", "expected_revision": 2, **updates})
    assert failed.status_code == 503
    assert client.get(branch).json() == before and client.get(history + "/3").status_code == 404
    assert client.get(history + "/1").json() == one and client.get(history + "/2").json() == two
    assert [v["revision"] for v in client.get(history).json()] == [2, 1]

    with pytest.raises(DBAPIError), isolated_engine.begin() as connection:
        connection.execute(text("UPDATE scenario_versions SET scenario_name = 'changed'"))
    with pytest.raises(DBAPIError), isolated_engine.begin() as connection:
        connection.execute(text("DELETE FROM scenario_versions"))
    with pytest.raises(DBAPIError), isolated_engine.begin() as connection:
        connection.execute(text("TRUNCATE scenario_versions"))
    assert client.delete(branch + "?revision=2").status_code == 200
    assert client.get(history + "/3").json()["branch_status"] == "archived"
    assert client.get(history + "/1").json() == one


def test_reads_use_frozen_json_even_if_evaluator_is_unavailable(client, db_session, monkeypatch):
    event_id = client.post("/api/v1/demo").json()["event_id"]
    base = f"/api/v1/events/{event_id}"
    change_id = client.get(base + "/impacts").json()["changes"][0]["id"]
    branch = client.post(base + "/scenarios", json={
        "name": "冻结结果", "change_id": change_id, "condition": {"kind": "occurrence", "occurs": True}
    }).json()
    url = f"/api/v1/scenarios/{branch['id']}/versions/1"
    old = client.get(url).json()
    assert old["scenario_id"] == branch["id"] and old["baseline_fingerprint"] == branch["baseline_hash"]
    assert old["conditions_snapshot"][0]["original_value"] == branch["original_condition"]
    # Alter only the test transaction's current result. The archived copy has
    # independent JSON and must not depend on parsing the current branch.
    current = db_session.get(Scenario, UUID(branch["id"]))
    current.result = {"engine_version": "test-only-new-format"}
    db_session.flush()
    db_session.expire_all()

    def unexpected(*args, **kwargs):
        raise AssertionError("Historical reads must not evaluate or present the current branch")

    monkeypatch.setattr("app.services.scenarios.evaluate_conditions", unexpected)
    assert client.get(url).json() == old
    assert client.get(f"/api/v1/scenarios/{uuid4()}/versions/1").status_code == 404
    assert client.get(f"/api/v1/scenarios/{uuid4()}/versions").status_code == 404
