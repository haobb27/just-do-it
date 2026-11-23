"""Cross-check the frozen release archives and M4 backtest records via the local read API."""

import json
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
ARCHIVES = {
    "vllm-stable-30d-2025-v1": ("historical-protocol.json", "vllm-2025-release-metadata.json"),
    "transformers-stable-30d-2025-v1": (
        "transformers-historical-protocol.json", "transformers-2025-release-metadata.json",
    ),
}
PRECISION = Decimal("0.000001")
BASELINE = Decimal("0.50")


def get(path):
    response = httpx.get(f"http://127.0.0.1:8000/api/v1{path}", timeout=10, trust_env=False)
    response.raise_for_status()
    return response.json()


def stamp(value):
    return datetime.fromisoformat(value)


def load(name):
    return json.loads((ROOT / "data" / "historical" / name).read_text(encoding="utf-8"))


def audit(dataset, protocol_file, archive_file):
    plan, original = load(protocol_file), load(archive_file)
    archive = dataset["archive"]
    version = archive["version"]
    assert archive["protocol"] == plan["protocol"] == original["protocol"]
    archive_releases = original["stable_releases"]
    fields = ("id", "tag_name", "published_at", "html_url", "url")
    assert [tuple(row[key] for key in fields) for row in dataset["archive_releases"]] == [
        tuple(row[key] for key in fields) for row in archive_releases
    ]
    assert dataset["rule"]["window_days"] == plan["window_days"]
    assert Decimal(dataset["rule"]["threshold"]) == plan["threshold"]
    cases = sorted(dataset["cases"], key=lambda case: stamp(case["period_start"]))
    assert len(cases) == plan["reference_windows"] + plan["holdout_windows"]
    for index, case in enumerate(cases):
        start = stamp(plan["start"]) + timedelta(days=plan["window_days"] * index)
        end = start + timedelta(days=plan["window_days"])
        assert stamp(case["period_start"]) == start and stamp(case["period_end"]) == end
        assert stamp(case["available_at"]) == end + timedelta(days=1)
        assert Decimal(case["value"]) == sum(start <= stamp(release["published_at"]) < end for release in archive_releases)
        assert case["role"] == ("reference" if index < plan["reference_windows"] else "holdout")
        assert case["report_url"] == archive["source_url"]
    cutoff = stamp(plan["end"]) + timedelta(days=1)
    saved = next(
        report for report in get(f"/forecast-datasets/{dataset['id']}/backtests")
        if report["dataset_version"] == version and stamp(report["cutoff"]) == cutoff
    )
    held_out = [case for case in cases if case["role"] == "holdout" and stamp(case["available_at"]) <= cutoff]
    scores, baseline_scores, audit_rows = [], [], []
    for case, row in zip(held_out, saved["rows"], strict=True):
        threshold = Decimal(dataset["rule"]["threshold"])
        cutoff_at_start = stamp(case["period_start"])
        assert row["case_id"] == case["case_id"] and stamp(row["as_of"]) == cutoff_at_start
        references = [sample for sample in cases if sample["role"] == "reference" and stamp(sample["available_at"]) <= cutoff_at_start]
        references.sort(key=lambda sample: (stamp(sample["available_at"]), sample["case_id"]))
        successes = sum(Decimal(sample["value"]) >= threshold for sample in references)
        outcome = Decimal(case["value"]) >= threshold
        assert cutoff_at_start < stamp(row["outcome_available_at"]) == stamp(case["available_at"])
        assert row["outcome"] == outcome
        estimate = row["estimate"]
        expected_ids = [sample["case_id"] for sample in references]
        assert estimate["sample_case_ids"] == expected_ids and estimate["sample_count"] == len(expected_ids)
        assert estimate["positive_count"] == successes
        assert estimate["method"] == "empirical_frequency"
        assert estimate["model_version"] == saved["model_version"] == "binary-reference-frequency-v1"
        assert len(references) >= 5, "The reviewed archival cohort should have at least five past reference windows."
        probability = (Decimal(successes) / len(references)).quantize(Decimal("0.00001"))
        score = ((probability - int(outcome)) ** 2).quantize(PRECISION)
        baseline_score = ((BASELINE - int(outcome)) ** 2).quantize(PRECISION)
        assert Decimal(estimate["probability"]) == probability and Decimal(row["brier_score"]) == score
        scores.append(score)
        baseline_scores.append(baseline_score)
        audit_rows.append({
            "case_id": row["case_id"], "as_of": row["as_of"], "outcome_available_at": row["outcome_available_at"],
            "reference_ids": expected_ids, "reference_count": len(expected_ids), "probability": str(probability),
            "outcome": outcome, "brier_score": str(score), "baseline_brier_score": str(baseline_score),
        })
    average = (sum(scores) / len(scores)).quantize(PRECISION)
    baseline_average = (sum(baseline_scores) / len(baseline_scores)).quantize(PRECISION)
    assert saved["scored_count"] == len(scores) and Decimal(saved["mean_brier_score"]) == average
    if baseline := saved.get("baseline"):
        assert baseline["scored_count"] == len(scores) and Decimal(baseline["mean_brier_score"]) == baseline_average
    return {
        "dataset_id": dataset["id"], "dataset_version": version, "stored_backtest_id": saved["id"],
        "official_archive": archive["publisher_url"], "release_count": len(archive_releases),
        "reference_windows": plan["reference_windows"], "scored_windows": len(scores),
        "mean_brier_score": str(average), "baseline_probability": str(BASELINE), "baseline_brier_score": str(baseline_average),
        "score_difference": str(average - baseline_average), "rows": audit_rows,
    }


if __name__ == "__main__":
    assert get("/status")["llm"]["zero_call_limit"]
    datasets = {
        item["archive"]["protocol"]: get(f"/forecast-datasets/{item['id']}")
        for item in get("/forecast-datasets?is_demo=false") if item["archive"]
    }
    print(json.dumps({
        "mode": "retrospective_archive_audit",
        "archives": [audit(datasets[protocol], *files) for protocol, files in ARCHIVES.items()],
    }, ensure_ascii=False, indent=2))
