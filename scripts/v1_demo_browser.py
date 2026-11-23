"""Exercise the real V1 APIs from Chrome against a fresh PostgreSQL test schema."""

import argparse
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ORIGIN = "http://127.0.0.1:3000"


class Acceptance:
    def __init__(self, child, output):
        self.child = child
        self.output = output
        self.requests = []
        self.steps = []
        self.data = {}

    def read(self):
        line = self.child.stdout.readline()
        if not line:
            raise RuntimeError("Integration API stopped; inspect backend.log")
        return json.loads(line)

    def bridge(self, action, **values):
        self.child.stdin.write(json.dumps({"action": action, **values}, ensure_ascii=True) + "\n")
        self.child.stdin.flush()
        return self.read()

    def api(self, method, path, body=None):
        response = self.bridge("api", method=method, path=path,
                               headers={"content-type": "application/json"}, body=None if body is None else json.dumps(body))
        self.record(method, path, response)
        return response["status"], json.loads(response["body"])

    def record(self, method, path, response):
        result = {"method": method, "path": path, "status": response["status"], "request_id": response["headers"].get("x-request-id")}
        if response["status"] >= 400:
            result["code"] = json.loads(response["body"])["error"]["code"]
        self.requests.append(result)

    def route(self, route):
        request = route.request
        url = urlsplit(request.url)
        if f"{url.scheme}://{url.netloc}" != ORIGIN:
            self.data.setdefault("blocked_external_requests", []).append(url.hostname)
            route.abort()
        elif url.path.startswith("/api/v1/"):
            path = url.path + (f"?{url.query}" if url.query else "")
            headers = {key: request.headers[key] for key in ("content-type", "origin") if key in request.headers}
            response = self.bridge("api", method=request.method, path=path, headers=headers, body=request.post_data)
            self.record(request.method, path, response)
            route.fulfill(status=response["status"], body=response["body"], headers={
                name: value for name, value in response["headers"].items()
                if name in {"content-type", "cache-control", "x-request-id", "www-authenticate"}
            })
        elif request.method == "GET":
            route.continue_()
        else:
            route.abort()

    def checkpoint(self, name):
        self.steps.append(name)
        self.save()
        print(name, flush=True)

    def save(self):
        (self.output / "integration-evidence.json").write_text(json.dumps({
            **self.data, "checkpoints": self.steps, "api_requests": self.requests,
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_flow(app, page, base_time):
    def post(suffix, button, method="POST", expected=201):
        with page.expect_response(lambda response: response.request.method == method and urlsplit(response.url).path.endswith(suffix)) as hit:
            button.click()
        response = hit.value
        assert response.status == expected, (response.url, response.status, response.text())
        return response.json()

    def read(path):
        status, data = app.api("GET", path)
        assert status == 200, (path, status, data)
        return data

    openapi = read("/openapi.json")
    app.data["checked_api_contract"] = {"description": openapi["info"]["description"], "path_count": len(openapi["paths"])}
    assert "verifiable forecasts" in openapi["info"]["description"]
    for path, method in (
        ("/api/v1/demo", "post"), ("/api/v1/events/{event_id}/analysis", "get"),
        ("/api/v1/events/{event_id}/impacts", "get"), ("/api/v1/events/{event_id}/scenarios/{scenario_id}", "patch"),
        ("/api/v1/events/{event_id}/forecasts/{forecast_id}/versions", "post"),
        ("/api/v1/events/{event_id}/forecasts/{forecast_id}/reviews", "post"),
    ):
        assert method in openapi["paths"][path], (path, method)
    assert page.goto(ORIGIN, wait_until="domcontentloaded").status == 200
    expect(page.get_by_role("heading", name="资讯仪表盘")).to_be_visible()
    expect(page.get_by_text("V1 · AI 行业", exact=True)).to_be_visible()
    expect(page.get_by_text("本地模型调用上限为 0")).to_be_visible()
    app.checkpoint("01 首页、路由与模型零限额")

    ingestion = post("/ingestions", page.get_by_role("button", name="抓取最新资讯"), expected=200)
    assert ingestion["inserted"] == 1
    statuses = {item["source_name"]: item for item in ingestion["results"]}
    assert statuses["Hugging Face Blog"]["error"].startswith("FEED_TIMEOUT:")
    assert statuses["OpenAI News"]["status"] == "ok"
    expect(page.get_by_text("[集成测试 RSS] 固定对照资讯")).to_be_visible()
    expect(page.get_by_role("button", name="分析这条资讯")).to_be_disabled()
    control = read("/api/v1/news?data_mode=live")["items"][0]
    model_status, refused = app.api("POST", f"/api/v1/news/{control['id']}/analyze")
    assert model_status == 429 and refused["error"]["code"] == "LLM_CALL_LIMIT_REACHED"
    app.data["ingestion"] = ingestion
    app.checkpoint("02 同批次 RSS 成功及超时隔离，直接模型请求仍被拒绝")

    demo = post("/demo", page.get_by_role("button", name="加载自编演示"), expected=200)
    info = read(f"/api/v1/news/{demo['news_id']}")
    event = demo["event_id"]
    event_path = f"/events/{event}"
    api = f"/api/v1{event_path}"
    item = page.locator(".news-item").filter(has_text="[集成测试演示]")
    expect(item.get_by_text("自编演示 · 非模型")).to_be_visible()
    item.get_by_role("link", name="查看事件 →").click()
    expect(page).to_have_url(ORIGIN + event_path)
    expect(page.get_by_role("heading", level=1, name=info["title"])).to_be_visible()
    page.get_by_role("link", name="结构分析与引用", exact=True).click()
    expect(page.get_by_role("heading", name="引用片段与原文")).to_be_visible()
    expect(page.get_by_text("自编演示 · 不适用核验")).to_be_visible()
    expect(page.get_by_role("link", name="引用 [1]", exact=True).first).to_be_visible()
    analysis = read(f"{api}/analysis")
    assert analysis["is_demo"] and analysis["generation_method"] == "demo_fixture" and analysis["analysis"]["summary_kind"] == "assumption"
    assert analysis["evidence"][0]["quote"] == info["summary"] and analysis["evidence"][0]["url"] == info["url"]
    app.data["news"] = info
    app.data["analysis"] = analysis
    app.checkpoint("03 同一条演示资讯经真实 Demo API 和证据校验保存并回读")

    page.get_by_role("link", name="事件详情", exact=True).click()
    view = page.get_by_role("region", name="事件影响关系")
    expect(view.get_by_text("间接推断 · 方向不明").first).to_be_visible()
    graph = read(f"{api}/impacts")
    assert len(graph["changes"]) == 3 and len(graph["impacts"]) == 5
    change = next(item for item in graph["changes"] if item["description"] == "计划开放自动评测工具")
    root = next(item for item in graph["impacts"] if item["description"] == "工具复用路径")
    indirect = next(item for item in graph["impacts"] if item["description"] == "学习成本可能变化")
    assert change["id"] in root["change_ids"] and root["id"] in indirect["parent_ids"] and len(indirect["parent_ids"]) == 2
    assert root["evidence_ids"] == change["evidence_ids"] == [graph["evidence"][0]["id"]]
    app.data["impact_graph"] = graph
    app.checkpoint("04 M2 三个变化、五条真实存储的影响及多上游证据链接")

    view.locator(f"#change-{change['id']}").get_by_role("link", name="创建假设").click()
    expect(page.get_by_label("关键变化")).to_have_value(change["id"])
    page.get_by_label("分支名称").fill("[集成测试] 工具路径假设")
    branch = post("/scenarios", page.get_by_role("button", name="创建并推演"))
    branch_path = f"{event_path}/scenarios?branch={branch['id']}"
    expect(page).to_have_url(ORIGIN + branch_path)
    expect(page.get_by_text("路径失效 · 2")).to_be_visible()
    assert branch["result"]["counts"] == {"removed": 2, "recalculated": 1, "unresolved": 0, "unchanged": 2, "added": 0}
    revised_row = next(item for item in branch["result"]["changes"] if item["impact_id"] == indirect["id"])
    assert revised_row["removed_parent_ids"] == [root["id"]] and len(revised_row["active_change_ids"]) == 1
    page.get_by_label("假设条件").select_option("date")
    page.get_by_label("假设日期").fill((base_time + timedelta(days=20)).date().isoformat())
    edit = post(f"/scenarios/{branch['id']}", page.get_by_role("button", name="保存修改"), method="PATCH", expected=200)
    assert edit["revision"] == 2 and edit["baseline"] == branch["baseline"] and edit["result"]["counts"]["unresolved"] == 3
    page.reload()
    expect(page.get_by_text("依据不足 · 3")).to_be_visible()
    assert read(f"{api}/scenarios/{branch['id']}") == edit
    app.data["scenario"] = {"initial": branch, "edited": edit, "multi_parent_difference": revised_row}
    app.checkpoint("05 M3 创建、关闭起点、编辑日期、比较差异并刷新")

    start = base_time + timedelta(days=1)
    def advance(when):
        app.bridge("clock", value=when.isoformat())

    advance(start)
    page.get_by_role("link", name="基于此假设创建预测").click()
    page.get_by_role("combobox", name="影响关系").select_option(indirect["id"])
    page.get_by_label("观测指标", exact=True).fill("集成测试窗口内发布评测公告数")
    page.get_by_label("观察天数", exact=True).fill("2")
    conditional = post("/forecasts", page.get_by_role("button", name="保存预测"))
    assert conditional["probability"] is None and conditional["versions"][0]["estimate"]["status"] == "insufficient_evidence"
    assert conditional["definition"]["scenario"]["condition"] == edit["condition"]
    assert conditional["definition"]["scenario"]["scenario_id"] == branch["id"]
    assert conditional["definition"]["scenario"]["baseline_hash"] == edit["baseline_hash"]
    expect(page.get_by_role("link", name="查看关联假设")).to_be_visible()
    app.data["conditional_forecast"] = conditional
    app.checkpoint("06 M4 条件性预测引用 M3 冻结版本，保留空概率")

    page.get_by_role("link", name="创建预测", exact=True).click()
    rule = {"metric": "集成测试窗口内发布评测公告数", "unit": "次", "threshold": "1", "window_days": 2}

    def historical(name, offset, value, role="reference", released=None):
        begin = start + timedelta(days=offset)
        end = begin + timedelta(days=2)
        return {"case_id": name, "role": role, "period_start": begin.isoformat(), "period_end": end.isoformat(),
                "available_at": (released or end).isoformat(), "value": str(value),
                "report_url": f"https://example.invalid/v1-integration/{name}", "excerpt": "固定集成测试观测值。"}

    cases = [historical(f"reference-{n}", -60 + n * 4, int(n < 3)) for n in range(5)]
    cases += [historical("holdout-yes", -25, 1, "holdout"), historical("holdout-no", -15, 0, "holdout")]

    def import_dataset(name, rows):
        label = page.get_by_label("数据集 JSON", exact=True)
        if not label.is_visible():
            page.get_by_text("导入已核对的历史数据集", exact=True).click()
        label.fill(json.dumps({"name": name, "source_id": info["source_id"], "is_demo": True,
                               "rule": rule, "cases": rows}, ensure_ascii=False))
        return post("/forecast-datasets", page.get_by_role("button", name="导入数据集", exact=True))

    later = historical("reference-after-cutoff", -10, 1, released=start + timedelta(hours=2))
    test_code, rejection = app.api("POST", "/api/v1/forecast-datasets", {
        "name": "未公开资料拒收试验", "source_id": info["source_id"], "is_demo": True, "rule": rule, "cases": [later],
    })
    assert test_code == 422 and rejection["error"]["code"] == "FORECAST_REPORT_FROM_FUTURE"
    dataset_one = import_dataset("[集成测试] 五条公开参考", cases)
    page.get_by_label("历史参考数据集").select_option(dataset_one["id"])
    page.get_by_role("combobox", name="影响关系").select_option(indirect["id"])
    first = post("/forecasts", page.get_by_role("button", name="保存预测"))
    forecast_id = first["id"]
    detail_path = f"{event_path}/forecasts?forecast={forecast_id}"
    assert first["probability"] == "0.60000" and first["definition"]["impact_id"] == indirect["id"]
    assert first["definition"]["evidence_ids"] == indirect["evidence_ids"]
    expect(page).to_have_url(ORIGIN + detail_path)
    expect(page.get_by_text("版本 1 · 60%")).to_be_visible()
    app.data["initial_forecast"] = first
    app.checkpoint("07 通过浏览器导入历史参考，拒收未来资料并发布 60% 首版")

    advance(start + timedelta(hours=3))
    dataset_two = import_dataset("[集成测试] 更新到六条参考", [*cases, later])
    page.get_by_label("更新参考数据").select_option(dataset_two["id"])
    page.get_by_label("更新说明").fill("新资料达到可公开时间，保留旧版。")
    second = post("/versions", page.get_by_role("button", name="发布新版本"))
    assert second["versions"][0] == first["versions"][0] and second["probability"] == "0.66667"
    assert second["versions"][1]["estimate"]["sample_case_ids"][-1] == later["case_id"]
    status, early = app.api("POST", f"{api}/forecasts/{forecast_id}/reviews", {
        "expected_review": 0, "reviewer": "集成测试审核者", "rationale": "截止前应拒绝。", "reports": [],
    })
    assert status == 409 and early["error"]["code"] == "FORECAST_NOT_DUE"
    window_start = datetime.fromisoformat(second["definition"]["horizon_start"])
    advance(window_start)
    status, denied = app.api("POST", f"{api}/forecasts/{forecast_id}/versions", {
        "expected_version": 2, "dataset_id": dataset_two["id"], "note": "观察开始后发布测试",
    })
    assert status == 409 and denied["error"]["code"] == "FORECAST_WINDOW_STARTED"
    page.reload()
    expect(page.get_by_text("观察窗口已经开始，预测版本已锁定。")).to_be_visible()
    assert read(f"{api}/forecasts/{forecast_id}")["versions"] == second["versions"]
    app.data["updated_forecast"] = second
    app.data["window_revision_rejection"] = denied["error"]["code"]
    app.checkpoint("08 观察前发布第二版，观察开始后锁定版本并刷新")

    deadline = datetime.fromisoformat(second["definition"]["deadline"])
    as_of = deadline + timedelta(hours=2)
    advance(as_of)
    page.reload()
    page.get_by_label("审核人").fill("集成测试审核者")
    page.get_by_label("审核说明").fill("固定档案覆盖完整观察窗口，观测值为 1。")
    page.get_by_label("核验资料网址").fill("https://example.invalid/v1-integration/outcome-report")
    page.get_by_label("明确覆盖完整窗口的原文").fill("仅供集成验收：该窗口内发布 1 项公告。")
    page.get_by_label("资料公开时间").fill((deadline + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"))
    page.get_by_label("正式观测值").fill("1")
    resolved = post("/reviews", page.get_by_role("button", name="保存核验记录"))
    assert resolved["reviews"][0]["outcome"] == "occurred"
    assert [item["brier_score"] for item in resolved["versions"]] == ["0.160000", "0.111109"]
    page.reload()
    expect(page.get_by_text("已达标 · 集成测试审核者")).to_be_visible()
    expect(page.get_by_text("Brier Score · 0.111109")).to_be_visible()
    assert read(f"{api}/forecasts/{forecast_id}") == resolved
    assert read(f"{api}/forecasts/{conditional['id']}")["definition"] == conditional["definition"]
    assert read(f"{api}/impacts") == graph and read(f"{api}/analysis") == analysis
    app.data["resolved_forecast"] = resolved
    app.data["datasets"] = [dataset_one, dataset_two]
    app.checkpoint("09 到期审核、版本评分和浏览器刷新回读")

    page.clock.set_fixed_time(as_of)
    page.get_by_label("回测数据集").select_option(dataset_two["id"])
    run = post("/backtests", page.get_by_role("button", name="按当前公开数据回测"))
    assert run["scored_count"] == 2 and run["mean_brier_score"] == "0.260000"
    assert run["baseline"]["scored_count"] == 2 and run["baseline"]["mean_brier_score"] == "0.250000"
    assert all(later["case_id"] not in row["estimate"]["sample_case_ids"] for row in run["rows"])
    expect(page.get_by_text("2 个已评分 · Brier Score 0.260000", exact=False)).to_be_visible()
    page.reload()
    page.get_by_label("回测数据集").select_option(dataset_two["id"])
    expect(page.get_by_text("2 个已评分 · Brier Score 0.260000", exact=False)).to_be_visible()
    assert read(f"/api/v1/forecast-datasets/{dataset_two['id']}/backtests")[0] == run
    app.data["backtest"] = run
    app.checkpoint("10 回测按历史公开时点过滤样本并保存")

    for width in (375, 1280):
        page.set_viewport_size({"width": width, "height": 650})
        assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.get_by_role("link", name="查看关联影响").click()
    expect(page).to_have_url(f"{ORIGIN}{event_path}#impact-{indirect['id']}")
    path = view.locator(f"#impact-{indirect['id']}")
    expect(path).to_be_visible()
    expect(path).to_be_in_viewport()
    app.data["impact_anchor_in_viewport"] = True
    path.get_by_role("link", name="引用 [1]", exact=True).click()
    expect(page).to_have_url(f"{ORIGIN}{event_path}/analysis#evidence-1")
    expect(page.locator("#evidence-1 blockquote")).to_have_text(info["summary"])
    expect(page.locator("#evidence-1")).to_be_in_viewport()
    app.checkpoint("11 预测回链影响、引用和原始材料")


def main():
    argv = argparse.ArgumentParser()
    argv.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    argv.add_argument("--artifact", type=Path)
    args = argv.parse_args()
    output = args.artifact or args.root / ".artifacts" / ("v1-acceptance-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    output.mkdir(parents=True, exist_ok=False)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "TEMP": str(output), "TMP": str(output)}
    child_script = Path(__file__).with_name("v1_demo_api.py")
    with (output / "backend.log").open("w", encoding="utf-8") as log, subprocess.Popen([
        str(args.root / "backend/.venv/Scripts/python.exe"), "-B", str(child_script), "--root", str(args.root), "--artifact", str(output),
    ], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8", env=env) as child:
        app = Acceptance(child, output)
        try:
            ready = app.read()
            assert ready["ready"] and ready["database"] == "futurelens_test"
            app.data["environment"] = ready
            base_time = datetime.fromisoformat(ready["simulation_base"]).astimezone(timezone.utc).replace(hour=9, minute=0, second=0, microsecond=0)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe",
                    headless=True, args=["--disable-background-networking", "--no-proxy-server"])
                with browser.new_context(timezone_id="UTC", service_workers="block", viewport={"width": 1280, "height": 780}) as context:
                    context.route("**/*", app.route)
                    page = context.new_page()
                    page.set_default_timeout(12_000)
                    page.on("pageerror", lambda error: app.data.setdefault("page_errors", []).append(str(error)))
                    try:
                        run_flow(app, page, base_time)
                    except Exception:
                        (output / "failed-page.txt").write_text(page.locator("main").aria_snapshot(timeout=3000), encoding="utf-8")
                        raise
                browser.close()
            assert not app.data.get("blocked_external_requests") and not app.data.get("page_errors")
            app.data["persistence"] = app.bridge("verify")
            app.checkpoint("12 主库指纹一致，测试库模型审计为零")
        except Exception as error:
            app.data["failure"] = f"{type(error).__name__}: {error}"
            if child.poll() is None:
                try:
                    app.data["persistence_on_failure"] = app.bridge("verify")
                except (RuntimeError, BrokenPipeError):
                    pass
            raise
        finally:
            app.save()
            if child.poll() is None:
                child.stdin.close()


if __name__ == "__main__":
    main()
