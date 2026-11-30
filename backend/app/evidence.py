import hashlib
import json
import re
from typing import Annotated
from uuid import UUID

from pydantic import Field, HttpUrl, ValidationError

from app.errors import AppError
from app.schemas import (
    AnalysisOutput,
    Claim,
    EntityInput,
    ImpactInput,
    ImpactPaths,
    KnowledgeKind,
    References,
    StrictModel,
    Text,
)

EVIDENCE_ID_PATTERN = r"ev-[a-f0-9]{64}"


class ModelEvidenceReference(StrictModel):
    evidence_id: Annotated[str, Field(pattern=f"^{EVIDENCE_ID_PATTERN}$")]


class ModelAnalysisOutput(StrictModel):
    summary: Text
    summary_kind: KnowledgeKind
    summary_evidence_indices: References = Field(default_factory=list, exclude_if=lambda values: not values)
    significance: Annotated[list[Claim], Field(max_length=2)] = Field(default_factory=list, exclude_if=lambda values: not values)
    background: Annotated[list[Claim], Field(max_length=5)] = Field(default_factory=list)
    cross_domain: Annotated[list[Claim], Field(max_length=5)] = Field(default_factory=list)
    verification_questions: Annotated[list[Text], Field(max_length=8)] = Field(default_factory=list)
    entities: Annotated[list[EntityInput], Field(max_length=30)]
    changes: Annotated[list[Claim], Field(min_length=1, max_length=30)]
    evidence: Annotated[list[ModelEvidenceReference], Field(min_length=1, max_length=20)]
    impacts: Annotated[list[ImpactInput], Field(max_length=30)]
    impact_paths: ImpactPaths | None = None
    uncertainties: Annotated[list[Text], Field(min_length=1, max_length=20)]


def validation_failure(source, path, failure_type, rule, *, evidence_id=None,
                       code="ANALYSIS_UNGROUNDED_EVIDENCE"):
    def safe_uuid(value):
        try:
            return str(UUID(str(value)))
        except (ValueError, TypeError, AttributeError):
            return None

    error = AppError(code, "分析未通过来源与证据校验，未保存分析。", 502)
    error.validation_diagnostic = {
        "field_path": path,
        "failure_type": failure_type,
        "evidence_id": evidence_id if isinstance(evidence_id, str) and re.fullmatch(EVIDENCE_ID_PATTERN, evidence_id) else None,
        "source_id": safe_uuid(source.get("source_id")),
        "news_item_id": safe_uuid(source.get("news_item_id")),
        "rule": rule,
    }
    return error


def evidence_candidates(source: dict) -> list[dict]:
    if "evidence_sources" in source:
        candidates = {}
        for row in source["evidence_sources"]:
            metadata = {key: value for key, value in row.items() if key not in {"title", "summary", "page_excerpt"}}
            for item in evidence_candidates(row):
                candidates.setdefault((item["url"], item["text"]), dict(item, **metadata))
        return list(candidates.values())
    try:
        url = HttpUrl(source["url"])
    except (ValidationError, KeyError):
        raise validation_failure(source, "source.url", "invalid_source_url", "http_url") from None
    if str(url) != source["url"]:
        raise validation_failure(source, "source.url", "source_url_not_round_trippable", "exact_source_url")
    candidates = []
    for field in ("title", "summary", "page_excerpt"):
        if field not in source:
            continue
        text = source[field]
        start = 0
        while start < len(text):
            stop = min(start + 500, len(text))
            if stop < len(text):
                boundary = max(text.rfind(separator, start, stop) for separator in (" ", "\n", "。", "."))
                if boundary > start:
                    stop = boundary + 1
            raw = text[start:stop]
            left = start + len(raw) - len(raw.lstrip())
            right = stop - (len(raw) - len(raw.rstrip()))
            if left < right:
                quote = text[left:right]
                identity = ["evidence-v1", source.get("news_item_id"), source.get("source_id"), field, left, right, quote, source["url"], *([source["material_id"]] if source.get("material_id") else [])]
                evidence_id = "ev-" + hashlib.sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
                candidates.append({"evidence_id": evidence_id, "text": quote, "url": source["url"], "field": field, "start": left, "end": right, "is_fragment": len(text) > 500 or field == "page_excerpt"})
            start = stop
    if not candidates:
        raise validation_failure(source, "source", "missing_evidence", "nonempty_source_excerpt")
    return candidates


def citation_kind(candidate: dict, source: dict) -> KnowledgeKind:
    kind = candidate.get("source_kind", source["source_kind"])
    if kind == "official" and not candidate["is_fragment"]:
        return KnowledgeKind.OFFICIAL_STATEMENT
    if "evidence_sources" in source and candidate["role"] == "independent_media":
        return KnowledgeKind.MEDIA_REPORT
    return KnowledgeKind.INFERENCE


def dossier_citations(output: AnalysisOutput, source: dict) -> list[dict]:
    candidates = {(row["url"], row["text"]): row for row in evidence_candidates(source)}
    citations = []
    for index, evidence in enumerate(output.evidence):
        item = candidates.get((str(evidence.url), evidence.quote))
        if item is None or citation_kind(item, source) != evidence.kind:
            raise validation_failure(source, f"evidence[{index}]", "citation_mismatch", "exact_source_and_kind")
        citations.append(item)
    if len({item["independence_group"] for item in citations}) < 2:
        raise validation_failure(source, "evidence", "insufficient_origins", "two_independent_origins_required")
    claims = [(output.summary_kind, output.summary_evidence_indices)]
    claims += [(claim.kind, claim.evidence_indices) for claim in [*output.changes, *output.background]]
    for kind, refs in claims:
        if kind == KnowledgeKind.OFFICIAL_STATEMENT and not all(
            output.evidence[index].kind == KnowledgeKind.OFFICIAL_STATEMENT for index in refs
        ):
            raise validation_failure(source, "claims", "nonofficial_source", "official_source_required", code="ANALYSIS_FALSE_OFFICIAL")
        if kind == KnowledgeKind.MEDIA_REPORT and (not refs or not all(
            output.evidence[index].kind == KnowledgeKind.MEDIA_REPORT for index in refs
        )):
            raise validation_failure(source, "claims", "nonmedia_source", "media_source_required")
    return citations


def model_source(source: dict) -> dict:
    return {**source, "evidence_candidates": evidence_candidates(source)}


def _schema_diagnostic(exc: ValidationError, source: dict):
    issue = exc.errors(include_url=False, include_context=False, include_input=False)[0]
    allowed = set(ModelAnalysisOutput.model_fields) | {"evidence_id", "quote", "url", "description", "kind", "evidence_indices", "change_indices", "parent_indices", "reasoning", "target", "direction", "name", "entity_type"}
    path = "$"
    for part in issue["loc"]:
        if type(part) is int:
            path += f"[{part}]"
        elif part in allowed:
            path += "." + part
        else:
            path += ".<extra>"
    failure_type = "invalid_model_schema"
    if issue["loc"] == ("evidence",) and issue["type"] in {"missing", "too_short"}:
        failure_type = "missing_evidence"
    elif "evidence_id" in issue["loc"]:
        failure_type = "invalid_evidence_id"
    elif issue["loc"] and issue["loc"][0] == "evidence" and issue["type"] == "extra_forbidden":
        failure_type = "forbidden_freeform_evidence"
    return validation_failure(source, path, failure_type, "model_evidence_schema", code="LLM_INVALID_OUTPUT")


def validate_official_support(output: AnalysisOutput, source: dict, candidates: list[dict]) -> None:
    complete_candidates = {item["text"] for item in candidates if not item["is_fragment"]}
    official_quotes = {
        index: item.quote for index, item in enumerate(output.evidence)
        if item.kind == KnowledgeKind.OFFICIAL_STATEMENT and item.quote in complete_candidates
    }
    if output.summary_kind == KnowledgeKind.OFFICIAL_STATEMENT and output.summary not in official_quotes.values():
        raise validation_failure(source, "summary", "unsupported_official_statement", "exact_official_evidence_required")
    for index, claim in enumerate([*output.changes, *output.background]):
        if claim.kind == KnowledgeKind.OFFICIAL_STATEMENT and not any(
            claim.description == official_quotes.get(ref) for ref in claim.evidence_indices
        ):
            raise validation_failure(
                source, f"changes[{index}].description", "unsupported_official_statement", "exact_official_evidence_required"
            )


def resolve_model_output(content: str, source: dict) -> AnalysisOutput:
    try:
        model = ModelAnalysisOutput.model_validate_json(content)
    except ValidationError as exc:
        raise _schema_diagnostic(exc, source) from None
    candidates = {item["evidence_id"]: item for item in evidence_candidates(source)}
    evidence = []
    for index, ref in enumerate(model.evidence):
        candidate = candidates.get(ref.evidence_id)
        if candidate is None:
            raise validation_failure(source, f"evidence[{index}].evidence_id", "unknown_evidence_id", "candidate_id_membership", evidence_id=ref.evidence_id)
        evidence.append({
            "quote": candidate["text"], "url": candidate["url"],
            "kind": citation_kind(candidate, source),
        })
    kinds = [("summary_kind", model.summary_kind)]
    for collection in ("changes", "impacts", "background", "cross_domain", "significance"):
        for index, claim in enumerate(getattr(model, collection)):
            path = f"{collection}[{index}]"
            kinds.append((path + ".kind", claim.kind))
            for position, ref in enumerate(claim.evidence_indices):
                if ref >= len(evidence):
                    raise validation_failure(source, f"{path}.evidence_indices[{position}]", "unknown_evidence_index", "evidence_index_bounds", code="LLM_INVALID_OUTPUT")
            if claim.kind in {KnowledgeKind.FACT, KnowledgeKind.OFFICIAL_STATEMENT} and not claim.evidence_indices:
                raise validation_failure(source, path + ".evidence_indices", "missing_evidence", "factual_claim_requires_evidence", code="LLM_INVALID_OUTPUT")
    for path, kind in kinds:
        if kind == KnowledgeKind.FACT:
            raise validation_failure(source, path, "unverified_fact", "single_source_not_verified", code="ANALYSIS_UNVERIFIED_FACT")
        if kind == KnowledgeKind.OFFICIAL_STATEMENT and source["source_kind"] not in {"official", "multiple"}:
            raise validation_failure(source, path, "nonofficial_source", "official_source_required", code="ANALYSIS_FALSE_OFFICIAL")
        if path.startswith(("impacts[", "cross_domain[", "significance[")) and kind not in {KnowledgeKind.INFERENCE, KnowledgeKind.ASSUMPTION}:
            raise validation_failure(source, path, "confirmed_impact", "impact_must_be_uncertain", code="ANALYSIS_CONFIRMED_IMPACT")
    payload = model.model_dump(mode="json")
    payload["evidence"] = evidence
    try:
        output = AnalysisOutput.model_validate(payload)
    except ValidationError as exc:
        raise _schema_diagnostic(exc, source) from None
    if "evidence_sources" in source:
        dossier_citations(output, source)
    validate_official_support(output, source, list(candidates.values()))
    return output
