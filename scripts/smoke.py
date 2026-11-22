import argparse
import base64
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
BASE = "http://127.0.0.1:8000"


def auth_headers():
    from app.config import get_settings

    settings = get_settings()
    if not settings.demo_access_configured:
        raise SystemExit("Configure .env.access before running authenticated smoke checks.")
    value = f"{settings.demo_access_username}:{settings.demo_access_password.get_secret_value()}"
    return {"Authorization": "Basic " + base64.b64encode(value.encode()).decode()}


def call(path, body=None):
    request = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **auth_headers()},
    )
    try:
        with urllib.request.urlopen(request, timeout=100) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, default=ROOT / ".artifacts/smoke.json")
    args = parser.parse_args()
    checks = {}
    for path in ["/health", "/api/v1/status", "/api/v1/sources", "/openapi.json"]:
        status, payload = call(path)
        assert status == 200, (path, status, payload)
        checks[path] = {"status": status}
        if path == "/api/v1/status" and payload["llm"]["configured"]:
            raise SystemExit("This smoke test requires a disabled model; it will not make a paid model call.")
    status, ingestion = call("/api/v1/ingestions", {})
    assert status == 200, ingestion
    checks["real_ingestion"] = ingestion
    status, second_ingestion = call("/api/v1/ingestions", {})
    assert status == 200, second_ingestion
    checks["repeat_ingestion"] = second_ingestion
    status, news = call("/api/v1/news?data_mode=live&limit=3")
    assert status == 200
    checks["live_news_total"] = news["total"]
    checks["analysis_without_credentials"] = []
    for item in news["items"]:
        status, analysis = call(f"/api/v1/news/{item['id']}/analyze", {})
        checks["analysis_without_credentials"].append(
            {
                "news": {key: item[key] for key in ("id", "title", "source_name", "url", "is_demo")},
                "status": status,
                "response": analysis,
                "model_called": False,
                "end_to_end_success": False,
            }
        )
        assert status == 503 and analysis["error"]["code"] == "LLM_NOT_CONFIGURED"
    status, demo = call("/api/v1/demo", {})
    assert status == 200
    event_id = demo["event_id"]
    status, event = call(f"/api/v1/events/{event_id}")
    assert status == 200 and event["is_demo"] and event["generation_method"] == "demo_fixture"
    status, analysis = call(f"/api/v1/events/{event_id}/analysis")
    assert status == 200 and analysis["is_demo"] and analysis["model_name"] is None
    checks["explicit_demo"] = {
        "event_id": event_id,
        "generation_method": event["generation_method"],
    }
    status, missing = call("/api/v1/events/00000000-0000-0000-0000-000000000000")
    assert status == 404 and missing["error"]["code"] == "EVENT_NOT_FOUND"
    checks["missing_event"] = status
    report = args.report
    report.write_text(json.dumps(checks, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(checks, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
