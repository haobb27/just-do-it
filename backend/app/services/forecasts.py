from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from pydantic import HttpUrl
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.forecast_schemas import (
    ForecastCreate,
    ForecastDefinition,
    ForecastOut,
    ForecastReviewOut,
    ForecastRule,
    ForecastSummary,
    ForecastVersionCreate,
    ForecastVersionOut,
    OutcomeReviewCreate,
)
from app.models import Event, Forecast, ForecastOutcome, ForecastReview, ForecastVersion, utcnow
from app.schemas import ImpactGraphOut, ImpactRelationOut
from app.services.event_links import graph_with_links
from app.services.forecast_datasets import find_dataset, load_cases, source_for_forecast, validate_report
from app.services.forecast_rules import ProbabilityEstimator, brier_score, reference_frequency
from app.services.impact_reviews import insufficient, require_approved, review_event
from app.services.scenario_forecasts import frozen_reference, revision_context
from app.services.scenarios import find_scenario, present


def world_forecast_context(
    db: Session, graph: ImpactGraphOut, impact: ImpactRelationOut, inactive: set[UUID],
):
    if graph.world is None:
        return None
    by_id = {item.id: item for item in graph.impacts}
    supporting_ids = set()
    related_ids = set()
    stack = [impact.id]
    while stack:
        current = by_id[stack.pop()]
        if current.id in supporting_ids or current.id in inactive:
            continue
        supporting_ids.add(current.id)
        stack.extend(current.parent_ids)
        if current.world and current.world.related_event_id:
            related_ids.add(current.world.related_event_id)
    related = []
    for event_id in sorted(related_ids):
        event = db.get(Event, event_id)
        if event is None or event.world is None:
            raise AppError("FORECAST_CONTEXT_MISSING", "预测引用的跨领域背景无法读取。", 409)
        related.append({"event_id": event.id, "title": event.title, "published_on": event.world["published_on"],
                        "url": event.news.url, "evidence_ids": [item.id for item in event.evidence]})
    return {"domains": graph.world.domains, "supporting_impact_ids": sorted(supporting_ids), "related_events": related}


def find_forecast(db: Session, event_id: UUID, forecast_id: UUID, *, lock: bool = False) -> Forecast:
    query = select(Forecast).where(Forecast.event_id == event_id, Forecast.id == forecast_id, Forecast.definition.is_not(None))
    if lock:
        query = query.with_for_update()
    branch = db.scalar(query)
    if branch is None:
        raise AppError("FORECAST_NOT_FOUND", "没有找到此事件下的预测。", 404)
    return branch


def forecast_summary(item: Forecast, now: datetime) -> ForecastSummary:
    status = "awaiting_review" if item.status == "open" and now >= item.horizon_end else item.status
    return ForecastSummary(id=item.id, definition=item.definition, probability=item.probability, status=status)


def read_forecast(db: Session, item: Forecast, now: datetime) -> ForecastOut:
    versions = db.scalars(select(ForecastVersion).where(ForecastVersion.forecast_id == item.id).order_by(ForecastVersion.version))
    reviews = list(db.scalars(select(ForecastReview).where(ForecastReview.forecast_id == item.id).order_by(ForecastReview.sequence)))
    outcome = reviews[-1].data["outcome"] if reviews else None
    score_outcome = {"occurred": True, "not_occurred": False}.get(outcome)
    history = []
    for row in versions:
        version = ForecastVersionOut.model_validate(row.data)
        if version.is_pre_window and version.definition.scenario is None:
            version.brier_score = brier_score(version.estimate.probability, score_outcome)
        history.append(version)
    return ForecastOut(
        **forecast_summary(item, now).model_dump(), revisions_open=item.status == "open" and item.scenario_id is None and now < item.horizon_start,
        versions=history,
        reviews=[ForecastReviewOut.model_validate(row.data) for row in reviews],
    )


def qualify(db, definition, now):
    if not definition.question.strip() or not definition.rule.metric.strip() or not definition.rule.unit.strip():
        insufficient("预测问题、观测指标和单位必须明确。")
    if now >= definition.horizon_start or definition.deadline <= definition.horizon_start:
        insufficient("观察窗口已开始或截止日期无效。")
    if not definition.evidence_ids:
        insufficient("缺少支持该路径的原始证据。")
    source = source_for_forecast(db, definition.source_id, definition.is_demo)
    if HttpUrl(source.website_url) != definition.source_website:
        insufficient("结果来源地址已经改变，请核对后重新拟定命题。")
    targets = {(definition.event_id, definition.impact_id)}
    targets.update((link.source.id, link.supporting_impact_id) for link in definition.event_links if link.supporting_impact_id)
    decisions = [require_approved(db, event_id, impact_id) for event_id, impact_id in sorted(targets)]
    primary = next(d["snapshot"] for d in decisions if d["impact_id"] == str(definition.impact_id))
    if set(primary["path"][-1]["evidence_ids"]) != {str(uid) for uid in definition.evidence_ids}:
        insufficient("命题原先引用的证据与当前路径不同，请重新拟定。")
    if definition.scenario:
        scenario = definition.scenario
        branch = present(*find_scenario(db, definition.event_id, UUID(scenario["scenario_id"]), lock=True))
        if branch.revision != scenario["revision"] or branch.baseline_hash != scenario["baseline_hash"]:
            insufficient("假设已修改，请重新选择分支。")
        if scenario.get("version_id"):
            # Recheck every selected supporting path under its event lock at publication.
            frozen_hashes = scenario["baseline_snapshot"].get("review_fingerprints") or {}
            for decision in decisions:
                if decision["snapshot"]["event_id"] == str(definition.event_id):
                    if frozen_hashes.get(decision["impact_id"]) != decision["fingerprint"]:
                        insufficient("冻结资料版本未核实或已变化，请重新建立分支并核对路径。")
        # A branch evaluates frozen evidence. A later review of another text cannot qualify the old branch.
        frozen = branch.baseline.graph
        frozen_paths = {str(row.id): row.model_dump(mode="json", exclude={"created_at"}) for row in frozen.impacts}
        frozen_quotes = {str(row.id): (str(row.url), row.quote) for row in frozen.evidence}
        frozen_changes = {str(row.id): row.model_dump(mode="json") for row in frozen.changes}
        for decision in decisions:
            snap = decision["snapshot"]
            if snap["event_id"] != str(definition.event_id):
                continue
            if (any(frozen_paths.get(p["id"]) != p for p in snap["path"])
                or any(frozen_changes.get(c["id"]) != c for c in snap["changes"])
                or any(frozen_quotes.get(e["id"]) != (e["url"], e["quote"]) for e in snap["evidence"])):
                insufficient("冻结分支与当前审核依据不一致，请重新建立情景。")
        current = {item.impact_id: item.disposition for item in branch.result.changes}
        for event_id, impact_id in targets:
            if event_id == definition.event_id and current.get(impact_id) != "unchanged":
                insufficient("所选影响在此假设下已移除或仍需重算。")
    return {"kind": "simulation" if definition.scenario else "reviewed", "paths": decisions}


def save_version(
    db: Session, item: Forecast, version: int, dataset_id: UUID | None, note: str, now: datetime,
    *, estimate: ProbabilityEstimator = reference_frequency,
) -> None:
    definition = ForecastDefinition.model_validate(item.definition)
    definition.admission = qualify(db, definition, now)
    cases = []
    if dataset_id is not None:
        dataset = find_dataset(db, dataset_id)
        if (dataset.source_id != definition.source_id or dataset.is_demo != definition.is_demo
            or ForecastRule.model_validate(dataset.data["rule"]) != definition.rule):
            raise AppError("FORECAST_DATASET_MISMATCH", "数据集须与预测的来源、演示类型和指标规则完全一致。", 422)
        cases = load_cases(dataset)
    result = estimate(
        [] if definition.world or definition.event_links else cases, definition.rule.threshold, now, conditional=definition.scenario is not None,
    )
    if definition.event_links:
        result.reason = "当前没有经过核对且适用于所选跨事件关联的参考样本。"
    elif definition.world and definition.scenario is None:
        result.reason = "试点领域尚无通过审查的同口径历史序列。"
    snapshot = ForecastVersionOut(
        version=version, created_at=now, data_cutoff=now, dataset_id=dataset_id, definition=definition,
        estimate=result, note=note, state_at_publication="simulation" if definition.scenario else "open",
    )
    if item.id is None:
        db.add(item)
        db.flush()
    db.add(ForecastVersion(forecast_id=item.id, version=version, dataset_id=dataset_id, created_at=now,
                           data=snapshot.model_dump(mode="json", exclude={"is_pre_window"})))
    item.definition = definition.model_dump(mode="json")
    item.probability = result.probability
    db.flush()


def create_forecast(db: Session, event: Event, body: ForecastCreate) -> ForecastOut:
    now = utcnow()
    source = source_for_forecast(db, body.source_id, event.is_demo)
    graph = graph_with_links(db, event)
    if graph.world and source.id != graph.world.source_id:
        raise AppError("WORLD_FORECAST_SOURCE_MISMATCH", "此试点命题须使用该事件记录的官方发布方核验。", 422)
    scenario = None
    inactive: set[UUID] = set()
    unavailable_links: set[UUID] = set()
    scenario_path_state = None
    if body.scenario_id is not None:
        review_event(db, event.id, lock=True)
        context = revision_context(db, event, body.scenario_id, body.scenario_revision, lock=True)
        scenario = frozen_reference(context, body.impact_id)
        scenario_path_state = context["paths"][str(body.impact_id)]
        graph = ImpactGraphOut.model_validate(scenario["baseline_snapshot"]["graph"])
        result = context["version"].result_snapshot
        inactive = {UUID(p["impact_id"]) for p in result["changes"] if p["disposition"] == "removed"}
        unavailable_links = {UUID(p["link_id"]) for p in result.get("event_links", [])
                             if p["disposition"] in {"removed", "unresolved"}}
    impact = next((item for item in graph.impacts if item.id == body.impact_id), None)
    if impact is None:
        raise AppError("FORECAST_IMPACT_NOT_FOUND", "请选择当前事件或分支基线中已保存的影响关系。", 422)
    by_id = {link.id: link for link in graph.event_links}
    if len(set(body.event_link_ids)) != len(body.event_link_ids) or set(body.event_link_ids) - by_id.keys():
        raise AppError("FORECAST_LINK_REFERENCE", "请从当前事件或所选假设的冻结基线选择不重复的关联。", 422)
    if unavailable_links.intersection(body.event_link_ids):
        raise AppError("FORECAST_LINK_UNAVAILABLE", "此假设下，所选关联已失效或尚待推演。", 422)
    links = [by_id[item] for item in body.event_link_ids]
    if any(side.published_on is None or side.published_on >= now.date() for link in links for side in (link.source, link.target)):
        raise AppError("FORECAST_LINK_TIME_UNVERIFIED", "关联两端的公布日期须已明确且早于本次预测的 UTC 日期。", 422)
    if body.intent == "publish" and scenario_path_state is not None and not scenario_path_state["eligible"]:
        insufficient(" ".join(scenario_path_state["reasons"]))
    rule = body.rule
    start = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    deadline = start + timedelta(days=rule.window_days)
    prefix = "在所保存的假设条件下，" if scenario is not None else ""
    question = (f"{prefix}从 {start:%Y-%m-%d %H:%M UTC} 到 {deadline:%Y-%m-%d %H:%M UTC}，"
                f"{source.name} 公布的「{rule.metric}」在此窗口内是否达到 {rule.threshold} {rule.unit}？")
    definition = ForecastDefinition(
        event_id=event.id, impact_id=impact.id, source_id=source.id, source_name=source.name,
        source_website=source.website_url, is_demo=event.is_demo, rule=rule, question=question,
        horizon_start=start, deadline=deadline, evidence_ids=impact.evidence_ids, scenario=scenario,
        requested_dataset_id=body.dataset_id,
        world=world_forecast_context(db, graph, impact, inactive), event_links=links,
    )
    item = Forecast(event_id=event.id, impact_id=impact.id, scenario_id=body.scenario_id,
                    proposition=question, horizon_start=start, horizon_end=deadline,
                    status=("simulation" if scenario else "open") if body.intent == "publish" else body.intent,
                    definition=definition.model_dump(mode="json"), created_at=now)
    if body.intent == "publish":
        save_version(db, item, 1, body.dataset_id, "初次预测", now)
    else:
        db.add(item)
        db.flush()
    return read_forecast(db, item, now)


def advance_forecast(db, item, action):
    now = utcnow()
    if action == "submit" and item.status == "draft":
        item.status = "pending_review"
    elif action == "publish" and item.status == "pending_review":
        definition = ForecastDefinition.model_validate(item.definition)
        save_version(db, item, 1, definition.requested_dataset_id, "审核后首次发布", now)
        item.status = "simulation" if definition.scenario else "open"
    else:
        raise AppError("FORECAST_STATE_CONFLICT", "预测状态已变化，请刷新。", 409)
    db.flush()
    return read_forecast(db, item, now)


def revise_forecast(db: Session, item: Forecast, body: ForecastVersionCreate) -> ForecastOut:
    now = utcnow()
    if item.status != "open" or item.scenario_id:
        insufficient("只有已发布的基线预测可以更新概率。")
    if now >= item.horizon_end:
        raise AppError("FORECAST_DEADLINE_PASSED", "预测已经截止，历史概率保持原样。", 409)
    if now >= item.horizon_start:
        raise AppError("FORECAST_WINDOW_STARTED", "观察窗口已经开始，发布预测版本的时间已截止。", 409)
    latest = db.scalar(select(ForecastVersion.version).where(ForecastVersion.forecast_id == item.id)
                       .order_by(ForecastVersion.version.desc()).limit(1))
    if latest != body.expected_version:
        raise AppError("FORECAST_STALE_VERSION", "预测已有新版本，请刷新后再发布。", 409)
    save_version(db, item, latest + 1, body.dataset_id, body.note, now)
    return read_forecast(db, item, now)


def review_forecast(db: Session, item: Forecast, body: OutcomeReviewCreate) -> ForecastOut:
    now = utcnow()
    if item.status in {"draft", "pending_review"}:
        insufficient("尚未发布的命题不能核验结果或评分。")
    if now < item.horizon_end:
        raise AppError("FORECAST_NOT_DUE", "预测尚未截止，截止后可检查结果。", 409)
    definition = ForecastDefinition.model_validate(item.definition)
    if definition.scenario is not None:
        raise AppError("FORECAST_CONDITIONAL_REVIEW", "现实资料暂无法判定此假设是否成立。", 409)
    previous = db.scalar(select(ForecastReview).where(ForecastReview.forecast_id == item.id)
                         .order_by(ForecastReview.sequence.desc()).limit(1))
    sequence = previous.sequence if previous else 0
    if sequence != body.expected_review:
        raise AppError("FORECAST_STALE_REVIEW", "已有新审核记录，请刷新后再保存。", 409)
    carried = ForecastReviewOut.model_validate(previous.data).reports if previous and not body.replace_previous else []
    for report in body.reports:
        validate_report(report, str(definition.source_website), now)
        if report.period_start != definition.horizon_start or report.period_end != definition.deadline:
            raise AppError("FORECAST_REPORT_WINDOW_MISMATCH", "只能用覆盖完整预测区间的资料判定结果。", 422)
    reports = list({
        (str(report.report_url), report.available_at, report.value): report for report in [*carried, *body.reports]
    }.values())
    if len(reports) > 24:
        raise AppError("FORECAST_REVIEW_LIMIT", "请在审核更正中选定最多 24 份适用资料。", 422)
    states = {report.value >= definition.rule.threshold for report in reports}
    if states == {True}:
        outcome, status = "occurred", "resolved"
    elif states == {False}:
        outcome, status = "not_occurred", "resolved"
    elif not states and body.unavailable:
        outcome, status = "undeterminable", "undeterminable"
    else:
        outcome, status = "uncertain", "awaiting_review"
    review = ForecastReviewOut(
        id=uuid4(), sequence=sequence + 1, reviewed_at=now, reviewer=body.reviewer, rationale=body.rationale,
        outcome=outcome, reports=reports, replaced_previous=body.replace_previous,
    )
    db.add(ForecastReview(id=review.id, forecast_id=item.id, sequence=review.sequence, created_at=now,
                          data=review.model_dump(mode="json")))
    current = db.scalar(select(ForecastOutcome).where(ForecastOutcome.forecast_id == item.id))
    if current is None:
        current = ForecastOutcome(forecast_id=item.id)
        db.add(current)
    current.outcome = outcome
    current.resolved_at = now.astimezone(timezone.utc)
    current.rationale = body.rationale
    current.evidence_ids = [str(review.id)] if reports else []
    item.status = status
    db.flush()
    return read_forecast(db, item, now)
