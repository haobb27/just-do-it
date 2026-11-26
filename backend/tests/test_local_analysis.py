import pytest

from app.adapters.local_analysis import local_schema, resolve_local
from app.errors import AppError
from app.evidence import evidence_candidates


def test_per_claim_ids_and_nested_dependency_reuse_existing_grounding(article_data):
    import json

    candidates = evidence_candidates(article_data)
    ref = "E2"
    claim = {"description": "根据测试材料推断。", "kind": "inference", "evidence_ids": [ref]}
    target = {"name": "测试机构", "entity_type": "organization"}
    effect = {**claim, "target": target, "direction": "unknown", "reasoning": "测试推断", "uncertainty": "待核实"}
    direct = {**effect, "indirect_effects": [{**effect, "description": "有条件的间接影响"}]}
    payload = dict(overview=claim, entities=[], background=[claim], changes=[{**claim, "direct_effects": [direct]}],
                   significance=[claim], cross_domain=[claim], uncertainties=["待核实"], verification_questions=["是否有后续材料？"])
    result = resolve_local(json.dumps(payload), article_data)
    assert result.evidence[0].quote == article_data["summary"]
    assert str(result.evidence[0].url) == article_data["url"]
    assert result.impact_paths[0].change_indices == [0] and result.impact_paths[1].parent_indices == [0]
    assert len(result.entities) == 1
    assert result.summary_evidence_indices == [0]
    assert result.significance[0].evidence_indices == [0]
    payload["changes"][0]["direct_effects"].append({**direct, "description": "根据测试材料推断"})
    deduplicated = resolve_local(json.dumps(payload), article_data)
    assert len(deduplicated.impacts) == 2
    assert deduplicated.impact_paths[1].parent_indices == [0]
    payload["changes"][0]["direct_effects"][-1]["evidence_ids"] = ["E99"]
    with pytest.raises(AppError, match="证据"):
        resolve_local(json.dumps(payload), article_data)
    payload["changes"][0]["direct_effects"].pop()
    schema = local_schema(candidates)
    assert ref in schema["$defs"]["CitedClaim"]["properties"]["evidence_ids"]["items"]["enum"]
    payload["overview"] = {**claim, "evidence_ids": ["E99"]}
    with pytest.raises(AppError, match="证据"):
        resolve_local(json.dumps(payload), article_data)
