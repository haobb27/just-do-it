import copy
import json
from dataclasses import asdict
from uuid import uuid4

import httpx
import pytest
from pydantic import HttpUrl
from sqlalchemy import func, select

from app.adapters.llm import OpenAICompatibleAdapter
from app.adapters.telemetry import CallTelemetry
from app.errors import AppError
from app.evidence import (
    SUPPORT_LIMITATION,
    UNCERTAIN_PREFIX,
    evidence_candidates,
    model_source,
    resolve_model_output,
)
from app.models import Entity, Event, EventChange, Evidence, ImpactRelation, ModelCall
from app.schemas import AnalysisOutput
from app.services.analysis import analyze_news, source_snapshot, validate_grounding


@pytest.fixture
def evidence_source():
    return {
        "news_item_id": "c98e7da2-e9e9-4d7c-9385-a3e551e975f2",
        "source_id": "2cbe7b64-d00f-43fd-89a1-0c274fc03e02",
        "title": "TEST ONLY: Example Lab announces a pilot",
        "summary": "Example Lab announced a pilot. No measured benefits were reported.",
        "url": "https://example.invalid/test-only/pilot",
        "source_name": "TEST ONLY source",
        "source_kind": "official",
        "published_at": None,
        "is_demo": False,
    }


def id_payload(source):
    candidate = evidence_candidates(source)[-1]
    return {
        "summary": candidate["text"],
        "summary_kind": "official_statement",
        "entities": [{"name": "Example Lab", "entity_type": "organization"}],
        "changes": [{"description": candidate["text"], "kind": "official_statement", "evidence_indices": [0]}],
        "evidence": [{"evidence_id": candidate["evidence_id"]}],
        "impacts": [{"target": "试点参与者", "description": "可能影响参与者流程，效果尚不确定。", "kind": "inference", "direction": "unknown", "evidence_indices": [0]}],
        "uncertainties": ["仅有测试摘要，没有独立核实或实测效果。"],
    }


def resolve(payload, source):
    return resolve_model_output(json.dumps(payload), source)


def test_analysis_evidence_candidates_are_stable_and_exact(evidence_source):
    candidates = evidence_candidates(evidence_source)
    assert candidates == evidence_candidates(copy.deepcopy(evidence_source))
    assert len(candidates) == 2
    for candidate in candidates:
        assert candidate["text"] == evidence_source[candidate["field"]][candidate["start"]:candidate["end"]]
        assert candidate["url"] == evidence_source["url"]
        assert len(candidate["evidence_id"]) == 67
    prepared = model_source(evidence_source)
    assert prepared["title"] == evidence_source["title"]
    assert prepared["summary"] == evidence_source["summary"]
    assert "evidence_candidates" not in evidence_source


@pytest.mark.parametrize("field,value", [
    ("news_item_id", "2cbe7b64-d00f-43fd-89a1-0c274fc03e02"),
    ("source_id", "c98e7da2-e9e9-4d7c-9385-a3e551e975f2"),
    ("summary", "Different test-only announcement."),
    ("url", "https://example.invalid/test-only/other"),
])
def test_analysis_evidence_stale_or_cross_source_ids_rejected(evidence_source, field, value):
    payload = id_payload(evidence_source)
    evidence_source[field] = value
    with pytest.raises(AppError) as error:
        resolve(payload, evidence_source)
    assert error.value.validation_diagnostic["failure_type"] == "unknown_evidence_id"
    assert error.value.validation_diagnostic["evidence_id"] == payload["evidence"][0]["evidence_id"]


@pytest.mark.parametrize("summary", ["Short pilot.", "a" * 600, "  A pilot.\n\nMore details unavailable.  ", "word " * 120, "中" * 600])
def test_analysis_evidence_short_and_long_excerpts_remain_locatable(evidence_source, summary):
    evidence_source["summary"] = summary
    candidates = [item for item in evidence_candidates(evidence_source) if item["field"] == "summary"]
    assert candidates
    for item in candidates:
        assert 1 <= len(item["text"]) <= 500
        assert item["text"] == summary[item["start"]:item["end"]]
    if len(summary) > 500:
        assert len(candidates) >= 2
    output = resolve(id_payload(evidence_source), evidence_source)
    validate_grounding(output, evidence_source)
    expected_kind = "inference" if len(summary) > 500 else "official_statement"
    assert output.summary_kind == expected_kind
    assert output.evidence[0].kind == expected_kind


def test_analysis_evidence_valid_ids_resolve_to_unchanged_public_contract(evidence_source):
    output = resolve(id_payload(evidence_source), evidence_source)
    assert set(output.model_dump()) == {"summary", "summary_kind", "entities", "changes", "evidence", "impacts", "uncertainties"}
    assert set(output.evidence[0].model_dump()) == {"quote", "url", "kind"}
    assert output.evidence[0].quote == evidence_source["summary"]
    assert str(output.evidence[0].url) == evidence_source["url"]
    validate_grounding(output, evidence_source)


@pytest.mark.parametrize("field,value", [("quote", "invented quote"), ("url", "https://evil.invalid/"), ("kind", "fact")])
def test_analysis_evidence_freeform_fields_forbidden(evidence_source, field, value):
    payload = id_payload(evidence_source)
    payload["evidence"][0][field] = value
    with pytest.raises(AppError) as error:
        resolve(payload, evidence_source)
    assert error.value.code == "LLM_INVALID_OUTPUT"
    assert error.value.validation_diagnostic["field_path"] == f"$.evidence[0].{field}"
    assert error.value.validation_diagnostic["failure_type"] == "forbidden_freeform_evidence"


@pytest.mark.parametrize("value", [[], None])
def test_analysis_evidence_missing_entries_rejected(evidence_source, value):
    payload = id_payload(evidence_source)
    if value is None:
        del payload["evidence"]
    else:
        payload["evidence"] = value
    with pytest.raises(AppError) as error:
        resolve(payload, evidence_source)
    assert error.value.validation_diagnostic["failure_type"] == "missing_evidence"


@pytest.mark.parametrize("refs", [[], [1], [99], [-1], [True], ["0"]])
def test_analysis_evidence_factual_reference_requirements_unchanged(evidence_source, refs):
    payload = id_payload(evidence_source)
    payload["changes"][0]["evidence_indices"] = refs
    with pytest.raises(AppError) as error:
        resolve(payload, evidence_source)
    assert error.value.code == "LLM_INVALID_OUTPUT"
    assert "evidence_indices" in error.value.validation_diagnostic["field_path"]


@pytest.mark.parametrize("quote", [
    "Example Lab achieved a 90% cost reduction.",
    "示例实验室宣布了一项试点。未报告实测收益。",
    "example Lab announced a pilot.",
    "Example Lab announced\na pilot.",
    "Example Lab announced  a pilot.",
    "Example Lab announced a pilot。",
])
def test_analysis_evidence_wrong_translated_or_normalized_quote_rejected(evidence_source, quote):
    payload = resolve(id_payload(evidence_source), evidence_source).model_dump(mode="json")
    payload["evidence"][0]["quote"] = quote
    with pytest.raises(AppError) as error:
        validate_grounding(AnalysisOutput.model_validate(payload), evidence_source)
    diagnostic = error.value.validation_diagnostic
    assert error.value.code == "ANALYSIS_UNGROUNDED_EVIDENCE"
    assert diagnostic["field_path"] == "evidence[0].quote"
    assert diagnostic["failure_type"] == "quote_not_found"
    assert diagnostic["rule"] == "exact_title_or_summary_substring"
    assert quote not in json.dumps(diagnostic)


@pytest.mark.parametrize("suffix", ["/", "?invented=1", "#invented"])
def test_analysis_evidence_url_mismatch_has_exact_field_and_id(evidence_source, suffix):
    payload = resolve(id_payload(evidence_source), evidence_source).model_dump(mode="json")
    payload["evidence"][0]["url"] += suffix
    with pytest.raises(AppError) as error:
        validate_grounding(AnalysisOutput.model_validate(payload), evidence_source)
    diagnostic = error.value.validation_diagnostic
    assert diagnostic == {
        "field_path": "evidence[0].url", "failure_type": "url_mismatch",
        "evidence_id": id_payload(evidence_source)["evidence"][0]["evidence_id"],
        "source_id": evidence_source["source_id"], "news_item_id": evidence_source["news_item_id"],
        "rule": "exact_source_url",
    }


def test_analysis_evidence_pydantic_outer_whitespace_and_url_normalization(evidence_source):
    payload = resolve(id_payload(evidence_source), evidence_source).model_dump(mode="json")
    payload["evidence"][0]["quote"] = " \n" + evidence_source["summary"] + "\t "
    output = AnalysisOutput.model_validate(payload)
    assert output.evidence[0].quote == evidence_source["summary"]
    validate_grounding(output, evidence_source)
    assert str(HttpUrl("https://EXAMPLE.invalid:443")) == "https://example.invalid/"


@pytest.mark.parametrize("url", ["https://example.invalid", "https://EXAMPLE.invalid/path", "https://example.invalid:443/path", "https://example.invalid/a b", "not-a-url"])
def test_analysis_evidence_lossy_source_url_rejected_before_transport(evidence_source, llm_settings, url):
    evidence_source["url"] = url
    def forbidden(request):
        pytest.fail("Invalid source must not consume a model request")
    with httpx.Client(transport=httpx.MockTransport(forbidden)) as client:
        adapter = OpenAICompatibleAdapter(llm_settings, client)
        with pytest.raises(AppError):
            adapter.analyze(evidence_source)
    assert adapter.telemetry.stage == "preflight"
    assert adapter.telemetry.diagnostic["validation"]["field_path"] == "source.url"


@pytest.mark.parametrize("field", ["summary_kind", "changes", "impacts"])
def test_analysis_evidence_valid_id_never_permits_verified_fact(evidence_source, field):
    payload = id_payload(evidence_source)
    if field == "summary_kind":
        payload[field] = "fact"
    else:
        payload[field][0]["kind"] = "fact"
    with pytest.raises(AppError) as error:
        resolve(payload, evidence_source)
    assert error.value.code == "ANALYSIS_UNVERIFIED_FACT"


@pytest.mark.parametrize("description", [
    "示例实验室宣布试点，但效果未核实。",
    "The pilot achieved a 90% cost reduction.",
    "measured benefits were reported.",
])
def test_analysis_evidence_ids_do_not_prove_semantic_support(evidence_source, description):
    payload = id_payload(evidence_source)
    payload["summary"] = description
    payload["changes"][0]["description"] = description
    output = resolve(payload, evidence_source)
    assert output.summary_kind == output.changes[0].kind == "inference"
    assert output.summary == output.changes[0].description == UNCERTAIN_PREFIX + description
    assert SUPPORT_LIMITATION in output.uncertainties
    assert output.evidence[0].kind == "official_statement"
    validate_grounding(output, evidence_source)


def test_analysis_evidence_split_negation_cannot_become_official_statement(evidence_source):
    evidence_source["summary"] = "X" * 495 + ". No measured benefits were reported."
    payload = id_payload(evidence_source)
    assert payload["summary"] == "measured benefits were reported."
    output = resolve(payload, evidence_source)
    assert output.summary_kind == output.changes[0].kind == output.evidence[0].kind == "inference"
    assert output.summary.startswith(UNCERTAIN_PREFIX)
    assert SUPPORT_LIMITATION in output.uncertainties
    validate_grounding(output, evidence_source)


@pytest.mark.parametrize("field", ["summary", "description"])
@pytest.mark.parametrize("overflow", [False, True])
def test_analysis_evidence_downgrade_length_boundary(evidence_source, field, overflow):
    payload = id_payload(evidence_source)
    description = "x" * (2000 - len(UNCERTAIN_PREFIX) + int(overflow))
    if field == "summary":
        payload["summary"] = description
    else:
        payload["changes"][0]["description"] = description
    if overflow:
        with pytest.raises(AppError) as error:
            resolve(payload, evidence_source)
        assert error.value.code == "LLM_INVALID_OUTPUT"
    else:
        output = resolve(payload, evidence_source)
        actual = output.summary if field == "summary" else output.changes[0].description
        assert len(actual) == 2000 and actual.startswith(UNCERTAIN_PREFIX)


def test_analysis_evidence_nonofficial_and_confirmed_impact_rejected(evidence_source):
    payload = id_payload(evidence_source)
    evidence_source["source_kind"] = "publisher"
    with pytest.raises(AppError) as error:
        resolve(payload, evidence_source)
    assert error.value.code == "ANALYSIS_FALSE_OFFICIAL"
    payload["summary_kind"] = "inference"
    payload["changes"][0]["kind"] = "assumption"
    output = resolve(payload, evidence_source)
    assert output.evidence[0].kind == "inference"
    validate_grounding(output, evidence_source)
    evidence_source["source_kind"] = "official"
    payload["impacts"][0]["kind"] = "official_statement"
    with pytest.raises(AppError) as error:
        resolve(payload, evidence_source)
    assert error.value.code == "ANALYSIS_CONFIRMED_IMPACT"


def test_analysis_evidence_inference_cannot_support_official_claim(evidence_source):
    payload = resolve(id_payload(evidence_source), evidence_source).model_dump(mode="json")
    payload["evidence"][0]["kind"] = "inference"
    with pytest.raises(AppError) as error:
        validate_grounding(AnalysisOutput.model_validate(payload), evidence_source)
    assert error.value.validation_diagnostic["rule"] == "official_evidence_required"


@pytest.mark.parametrize("mutation", ["quote", "url", "id"])
def test_analysis_evidence_model_cannot_override_server_candidates(evidence_source, mutation):
    payload = id_payload(evidence_source)
    injected = copy.deepcopy(evidence_candidates(evidence_source))
    if mutation == "quote":
        injected[-1]["text"] = "Injected statement never present in the excerpt."
    elif mutation == "url":
        injected[-1]["url"] = "https://evil.invalid/"
    else:
        injected[-1]["evidence_id"] = "ev-" + "1" * 64
        payload["evidence"][0]["evidence_id"] = injected[-1]["evidence_id"]
    evidence_source["evidence_candidates"] = injected
    if mutation == "id":
        with pytest.raises(AppError) as error:
            resolve(payload, evidence_source)
        assert error.value.validation_diagnostic["failure_type"] == "unknown_evidence_id"
    else:
        output = resolve(payload, evidence_source)
        assert output.evidence[0].quote == evidence_source["summary"]
        assert str(output.evidence[0].url) == evidence_source["url"]


@pytest.mark.parametrize("length,uncertainties", [(2000, 1), (20, 20)])
def test_analysis_evidence_downgrade_never_silently_truncates_or_drops_warning(evidence_source, length, uncertainties):
    payload = id_payload(evidence_source)
    payload["summary"] = "x" * length
    payload["uncertainties"] = ["Existing uncertainty"] * uncertainties
    with pytest.raises(AppError):
        resolve(payload, evidence_source)


def test_analysis_evidence_empty_source_rejected(evidence_source):
    evidence_source.update(title=" \t", summary="\n")
    with pytest.raises(AppError) as error:
        evidence_candidates(evidence_source)
    assert error.value.validation_diagnostic["failure_type"] == "missing_evidence"


def test_analysis_evidence_malicious_diagnostics_are_metadata_only(evidence_source, llm_settings, caplog):
    secret = llm_settings.llm_api_key.get_secret_value()
    payload = id_payload(evidence_source)
    payload["evidence"][0]["evidence_id"] = secret
    payload[secret] = secret
    evidence_source["source_name"] = secret
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}]}))) as client:
        adapter = OpenAICompatibleAdapter(llm_settings, client)
        with pytest.raises(AppError) as error:
            adapter.analyze(evidence_source)
    metadata = json.dumps(asdict(adapter.telemetry))
    assert secret not in metadata + caplog.text + str(error.value)
    assert evidence_source["summary"] not in metadata
    assert evidence_source["url"] not in metadata
    assert adapter.telemetry.diagnostic["validation"]["evidence_id"] is None


class FixedModel:
    def __init__(self, mutation):
        self.telemetry = CallTelemetry()
        self.mutation = mutation
        self.calls = 0

    def analyze(self, source):
        self.calls += 1
        payload = id_payload(source)
        self.telemetry.stage = "output_validation"
        if self.mutation == "unknown_id":
            payload["evidence"][0]["evidence_id"] = "ev-" + "0" * 64
        elif self.mutation == "missing_evidence":
            payload["evidence"] = []
        elif self.mutation == "fact":
            payload["summary_kind"] = "fact"
        output = resolve(payload, source)
        if self.mutation in {"quote", "url"}:
            public = output.model_dump(mode="json")
            public["evidence"][0][self.mutation] = "TEST_ONLY_INVALID_QUOTE" if self.mutation == "quote" else "https://example.invalid/wrong"
            output = AnalysisOutput.model_validate(public)
        return output


@pytest.mark.parametrize("mutation", [None, "unknown_id", "missing_evidence", "fact", "quote", "url"])
def test_analysis_evidence_persistence_and_durable_safe_audit(db_session, news, settings, mutation):
    models = (Event, Entity, EventChange, Evidence, ImpactRelation)
    before = {model: db_session.scalar(select(func.count()).select_from(model)) for model in models}
    settings.llm_max_calls = db_session.scalar(select(func.count()).select_from(ModelCall)) + 1
    adapter = FixedModel(mutation)
    request_id = str(uuid4())
    if mutation is None:
        event = analyze_news(db_session, news, adapter, settings, request_id=request_id)
        db_session.expire_all()
        stored = db_session.get(Event, event.id)
        validate_grounding(AnalysisOutput.model_validate(stored.analysis_json), source_snapshot(news))
        assert stored.input_snapshot["source_id"] == str(news.source_id)
        assert stored.evidence[0].verification_status == "unverified"
        assert "evidence_id" not in stored.analysis_json["evidence"][0]
        settings.llm_max_calls = 0
        assert analyze_news(db_session, news, adapter, settings).id == event.id
        assert adapter.calls == 1
    else:
        with pytest.raises(AppError):
            analyze_news(db_session, news, adapter, settings, request_id=request_id)
        assert {model: db_session.scalar(select(func.count()).select_from(model)) for model in models} == before
    call = db_session.scalar(select(ModelCall).where(ModelCall.request_id == request_id))
    assert call.status == ("succeeded" if mutation is None else "failed")
    assert adapter.calls == 1
    if mutation is not None:
        diagnostic = call.diagnostic["validation"]
        assert diagnostic["source_id"] == str(news.source_id)
        assert diagnostic["news_item_id"] == str(news.id)
        assert diagnostic["field_path"] and diagnostic["failure_type"] and diagnostic["rule"]
        assert news.title not in json.dumps(call.diagnostic)
        assert news.summary not in json.dumps(call.diagnostic)
        assert news.url not in json.dumps(call.diagnostic)
