from sqlalchemy import func, select

from app.adapters.local_translation import TranslationError
from app.models import Evidence, ForecastVersion, ModelCall, NewsItem
from app.services.translations import Task, news_task
from app.translate import render, run_batch
from app.translation_models import TranslationCache
from app.world_pilot import import_pilot


def test_software_release_title_keeps_official_project_and_version():
    inputs = {"title_zh": "Google Gen AI Python SDK v3.6.1", "summary_zh": "稳定版本发布。"}
    task = Task(inputs, software_release=True)

    def unexpected(_: str):
        raise AssertionError("A named software release does not need model inference")

    assert render(task, unexpected) == {**inputs, "title_zh": "Google Gen AI Python SDK v3.6.1 版本发布"}


def test_translation_projection_reuses_cache_and_invalidates_on_edit(client, db_session, news):
    news.title = "Test news about a company."
    news.summary = "The original summary about the event."
    db_session.commit()
    calls = []

    def fixture(text):
        calls.append(text)
        return "测试译文 " + str(len(calls))

    url = f"/api/v1/news/{news.id}"
    assert client.get(url).json()["translation"]["status"] == "pending"
    assert run_batch(db_session, fixture, "mock-test", 100)["news"]["translated"] == 1
    saved = client.get(url).json()
    assert saved["translation"]["title_zh"] == "测试译文 1"
    assert saved["translation"]["summary_zh"] == "测试译文 2"
    assert saved["title"] == news.title and saved["summary"] == news.summary and saved["url"] == news.url
    assert client.get(url).json() == saved
    run_batch(db_session, fixture, "mock-test-next", 100)
    assert len(calls) == 2 and client.get(url).json() == saved
    news.summary = "Edited English summary."
    db_session.commit()
    changed = client.get(url).json()["translation"]
    assert changed["status"] == "pending" and changed["title_zh"] is None
    assert changed["source_hash"] != saved["translation"]["source_hash"]

    def fail(_: str):
        raise TranslationError("number_mismatch")

    assert run_batch(db_session, fail, "mock-test", 100)["news"]["failed"] == 1
    assert client.get(url).json()["translation"]["status"] == "failed"
    assert db_session.get(NewsItem, news.id).summary == "Edited English summary."
    assert run_batch(db_session, fixture, "mock-test-next", 100)["news"]["failed"] == 1
    assert len(calls) == 2
    assert run_batch(db_session, fixture, "mock-test-next", 100, retry_failed=True)["news"]["translated"] == 1
    row = db_session.get(TranslationCache, news_task(news).key)
    history = row.content["prior_failures"]
    assert len(history) == 1
    assert history[0]["status"] == "failed" and history[0]["error"] == "number_mismatch"
    assert history[0]["method"] == "mock-test" and history[0]["updated_at"]
    assert client.get(url).json()["translation"]["title_zh"] == "测试译文 3"


def test_world_translation_keeps_raw_evidence_and_prediction_tables(client, db_session):
    policy, _ = import_pilot(db_session)
    db_session.commit()
    path = f"/api/v1/events/{policy.id}"
    before = client.get(f"{path}/analysis").json()
    original_count = {model: db_session.scalar(select(func.count()).select_from(model))
                      for model in (Evidence, ForecastVersion, ModelCall)}
    run_batch(db_session, lambda _: "测试中文", "mock-test", 100)
    translated = client.get(f"{path}/translations").json()
    quote = before["evidence"][0]["quote"]
    assert translated["translated"][quote] == "测试中文"
    assert client.get(f"{path}/analysis").json() == before
    world = client.get("/api/v1/world/events").json()[0]
    assert world["news"]["translation"]["title_zh"] == "测试中文"
    assert world["news"]["title"] == world["title"]
    assert world["news"]["official_url"] == before["evidence"][0]["url"]
    assert original_count == {model: db_session.scalar(select(func.count()).select_from(model)) for model in original_count}
    assert db_session.scalar(select(func.count()).select_from(TranslationCache)) > 2
