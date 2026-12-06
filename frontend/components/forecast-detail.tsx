"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { forecastApi, probabilityText, type Dataset, type Forecast, type ForecastVersion, type OfficialReport, type ReviewOutcome } from "@/lib/forecast-api";
import { formatTime } from "@/lib/format";
import type { ImpactGraph } from "@/lib/types";
import { translateText, words } from "@/lib/i18n";
import EventLinkList from "./event-links";
import { useTranslations, useZh } from "./translation-context";
import { useResource } from "@/lib/use-resource";
import { ErrorNotice, Loading, OriginalLink } from "./ui";

const reviewNames: Record<ReviewOutcome, string> = {
  occurred: "已达标", not_occurred: "未达标", uncertain: "待验证", undeterminable: "无法判定",
};

export function useForecastAction() {
  const active = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => () => active.current?.abort(), []);
  async function run(task: (signal: AbortSignal) => Promise<void>) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setError(null);
    try { await task(controller.signal); }
    catch (error) { if (!controller.signal.aborted) setError(error); }
    finally {
      active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return { busy, error, run };
}

export default function ForecastDetail({ forecast, graph, datasets, eventPath, onChange }: {
  forecast: Forecast; graph: ImpactGraph; datasets: Dataset[]; eventPath: string; onChange: () => void;
}) {
  const zh = useZh();
  const workflow = useForecastAction();
  const unpublished = forecast.status === "draft" || forecast.status === "pending_review";
  const definition = forecast.definition;
  const scenario = definition.scenario;
  const current = forecast.versions.at(-1);
  const review = forecast.reviews.at(-1);
  const impact = graph.impacts.find((item) => item.id === definition.impact_id);
  const revisionsOpen = forecast.revisions_open ?? (forecast.status === "open" && Date.parse(definition.horizon_start) > Date.now());
  const evidence = graph.evidence.filter((item) => definition.evidence_ids.includes(item.id));
  const available = datasets.filter((item) => item.source_id === definition.source_id && item.rule.metric === definition.rule.metric &&
    item.rule.unit === definition.rule.unit && Number(item.rule.threshold) === Number(definition.rule.threshold) && item.rule.window_days === definition.rule.window_days);
  return <>
    <section className="card" aria-label="预测详情">
      <h2>{zh(definition.question)}</h2>
      <p>{scenario ? "条件性预测 · 情景模拟" : "基线预测"} · {review ? reviewNames[review.outcome] :
        forecast.status === "draft" ? "草稿" : forecast.status === "pending_review" ? "待审核" :
        forecast.status === "simulation" ? "已保存模拟" : forecast.status === "open" ? "已发布 · 观察中" : "已到期 · 待验证"}</p>
      {unpublished && <button className="button" disabled={workflow.busy} onClick={() => void workflow.run(async signal => {
        await forecastApi.advance(definition.event_id, forecast.id, forecast.status === "draft" ? "submit" : "publish", signal);
        onChange();
      })}>{forecast.status === "draft" ? "提交待审核" : scenario ? "核验并保存情景模拟" : "核验并正式发布"}</button>}
      {!!workflow.error && <ErrorNotice title="预测准入失败" error={workflow.error}/>}
      {definition.admission ? <details><summary>发布时的路径审核与证据</summary>
        {definition.admission.paths.map(path => <div key={path.impact_id}>
          <p>人工裁决版本 {path.versions[path.impact_id]}</p>
          {path.snapshot.evidence.map(e => <div key={e.id}><OriginalLink url={e.url}>{e.source}</OriginalLink><blockquote>{e.quote}</blockquote></div>)}
        </div>)}</details> : <p>{unpublished ? "尚未生成发布审核快照。" : "历史版本未记录逐条人工准入裁决。"}</p>}
      <p><strong>{probabilityText(forecast.probability)}</strong></p>
      <p>{zh(current?.estimate.reason ?? "")}</p>
      <p className="small muted">{scenario ? "不确定因素：现有样本未覆盖该假设条件。" : "不确定因素：参考窗口数量和同口径样本的代表性。"}</p>
      {impact?.uncertainties.length ? <ul className="plain-list">{impact.uncertainties.map((item, index) => <li key={index}>{zh(item)}</li>)}</ul> : null}
      <dl className="metadata">
        {current && <div><dt>最近发布时间</dt><dd>{formatTime(current.created_at)}</dd></div>}
        <div><dt>观察开始</dt><dd>{formatTime(definition.horizon_start)}</dd></div>
        <div><dt>预测截止</dt><dd>{formatTime(definition.deadline)}</dd></div>
        <div><dt>结果来源</dt><dd><OriginalLink url={definition.source_website}>{definition.source_name}</OriginalLink></dd></div>
      </dl>
      <div className="citation-links"><Link className="text-link" href={`${eventPath}#impact-${definition.impact_id}`}>查看关联影响</Link>
        {evidence.map((item) => <Link key={item.id} className="text-link" href={`${eventPath}/analysis#evidence-${item.position + 1}`}>引用 [{item.position + 1}]</Link>)}
      </div>
      <EventLinkList links={definition.event_links} heading="预测快照中的跨事件证据" />
      {!!definition.world?.related_events.length && <ul className="plain-list">
        {definition.world.related_events.map((item) => <li key={item.event_id}>
          <Link className="text-link" href={`/events/${item.event_id}/analysis`}>{zh(item.title)}</Link> · {item.published_on}
          <OriginalLink url={item.url}>官方原文</OriginalLink>
        </li>)}
      </ul>}
      {scenario && <div><div className="citation-links">
        <Link className="text-link" href={`${eventPath}/scenarios?branch=${scenario.scenario_id}`}>查看关联假设</Link>
        <Link className="text-link" href={`${eventPath}/scenarios/history?branch=${scenario.scenario_id}&revision=${scenario.revision}`}>回看冻结修订</Link>
      </div>
        <p>{scenario.scenario_name ? `${zh(scenario.scenario_name)} · ` : ""}冻结版本 {scenario.revision} · {"conditions" in scenario ? `${scenario.conditions.length} 项联合条件` :
          scenario.condition.kind === "timing" ? `假设日期 ${scenario.condition.effective_on}` : scenario.condition.occurs ? "假设仍发生" : "假设未发生"}</p></div>}
    </section>
    <section className="card"><h2>历史版本</h2>
      <ol className="claim-list">{[...forecast.versions].reverse().map((item) => <li key={item.version}>
        <strong>版本 {item.version} · {probabilityText(item.estimate.probability)}</strong>
        <p>{zh(item.note)}</p>
        <p className="small">发布 {formatTime(item.created_at)} · 数据截止 {formatTime(item.data_cutoff)}</p>
        <p className="small">{item.estimate.method === "empirical_frequency" ? "历史参考频率" : item.estimate.method} · {item.estimate.model_version} · {item.estimate.positive_count}/{item.estimate.sample_count} 个达标</p>
        {item.estimate.observed_from && <p className="small">样本观测 {formatTime(item.estimate.observed_from)} 至 {formatTime(item.estimate.observed_until)} · 最晚公开 {formatTime(item.estimate.available_until)}</p>}
        {item.dataset_id && <p className="small">数据集 · {datasets.find((dataset) => dataset.id === item.dataset_id)?.name ?? item.dataset_id}</p>}
        {item.dataset_id && item.estimate.sample_count > 0 && <VersionEvidence version={item} datasetId={item.dataset_id} />}
        {item.is_pre_window === false ? <p className="small muted">观察开始后发布，此版不参与事前评分。</p> :
          <p className="small">{words.brier}（Brier Score） · {item.brier_score ?? "待评分"}</p>}
      </li>)}</ol>
      {revisionsOpen && current && <RevisionForm forecast={forecast} datasets={available} onChange={onChange} />}
      {forecast.status === "open" && !revisionsOpen && <p className="small muted">观察窗口已经开始，预测版本已锁定。</p>}
    </section>
    <section className="card"><h2>结果验证</h2>
      <p>覆盖完整观察窗口的资料中，{zh(definition.rule.metric)}达到 {definition.rule.threshold} {definition.rule.unit}即判达标。资料冲突或不足时保留待核验状态。</p>
      {unpublished ? <p>发布前不能录入正式结果。</p> : scenario ? <p>此分支需要能验证假设条件及结果的独立资料。</p> : forecast.status === "open" ?
        <p>到达截止时间后可录入覆盖整个窗口的官方资料。</p> : <ReviewForm forecast={forecast} onChange={onChange} />}
      <ol className="claim-list">{[...forecast.reviews].reverse().map((item) => <li key={item.id}>
        <strong>{reviewNames[item.outcome]} · {item.reviewer}</strong> <span>{formatTime(item.reviewed_at)}</span>
        <p>{zh(item.rationale)}</p>
        {item.reports.map((report, index) => <div key={`${report.report_url}-${index}`}>
          <blockquote>{report.excerpt}</blockquote>
          <p>观测值 {report.value} {definition.rule.unit} · 资料公开 {formatTime(report.available_at)}</p>
          <OriginalLink url={report.report_url}>查看核验资料</OriginalLink>
        </div>)}
      </li>)}</ol>
    </section>
  </>;
}

function VersionEvidence({ version, datasetId }: { version: ForecastVersion; datasetId: string }) {
  const [open, setOpen] = useState(false);
  const available = useResource(`forecast-sources:${datasetId}:${open}`, (signal) =>
    open ? forecastApi.dataset(datasetId, signal) : Promise.resolve(null));
  return <details onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>查看该版本实际使用的历史资料</summary>
    {open && (available.loading ? <Loading text="正在读取历史资料…" /> : available.error ?
      <ErrorNotice title="无法读取历史资料" error={available.error} retry={available.reload} /> :
      <ul className="plain-list">{available.data?.cases.filter((item) => version.estimate.sample_case_ids.includes(item.case_id)).map((item) => <li key={item.case_id}>
        <OriginalLink url={item.report_url}>{item.case_id}</OriginalLink> · 公开于 {formatTime(item.available_at)} · 观测值 {item.value}
        <blockquote>{item.excerpt}</blockquote>
      </li>)}</ul>)}
  </details>;
}

function RevisionForm({ forecast, datasets, onChange }: { forecast: Forecast; datasets: Dataset[]; onChange: () => void }) {
  const latest = forecast.versions[forecast.versions.length - 1];
  const [dataset, setDataset] = useState(latest.dataset_id ?? "");
  const [note, setNote] = useState("");
  const action = useForecastAction();
  return <form className="page-stack" onSubmit={(event) => {
    event.preventDefault();
    void action.run(async (signal) => {
      await forecastApi.revise(forecast.definition.event_id, forecast.id, { expected_version: latest.version, dataset_id: dataset || null, note }, signal);
      if (!signal.aborted) onChange();
    });
  }}>
    <label className="select-field">更新参考数据<select value={dataset} onChange={(e) => setDataset(e.target.value)}>
      <option value="">暂无参考数据</option>{datasets.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
    </select></label>
    <label className="select-field">更新说明<input required maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} /></label>
    <button type="submit" className="button" disabled={action.busy}>发布新版本</button>
    {!!action.error && <ErrorNotice title="更新预测失败" error={action.error} />}
  </form>;
}

function ReviewForm({ forecast, onChange }: { forecast: Forecast; onChange: () => void }) {
  const [reviewer, setReviewer] = useState("");
  const [rationale, setRationale] = useState("");
  const [url, setUrl] = useState("");
  const [quote, setQuote] = useState("");
  const [published, setPublished] = useState("");
  const [value, setValue] = useState("");
  const [replace, setReplace] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  const action = useForecastAction();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const definition = forecast.definition;
    void action.run(async (signal) => {
      const reports: OfficialReport[] = url ? [{
        report_url: url, excerpt: quote, period_start: definition.horizon_start, period_end: definition.deadline,
        available_at: new Date(published).toISOString(), value,
      }] : [];
      await forecastApi.review(definition.event_id, forecast.id, {
        expected_review: forecast.reviews.at(-1)?.sequence ?? 0, reviewer, rationale,
        reports, replace_previous: replace, unavailable,
      }, signal);
      if (!signal.aborted) onChange();
    });
  }
  return <form className="page-stack" onSubmit={submit}>
    <label className="select-field">审核人<input required value={reviewer} onChange={(e) => setReviewer(e.target.value)} /></label>
    <label className="select-field">审核说明<input required value={rationale} onChange={(e) => setRationale(e.target.value)} /></label>
    <label className="select-field">核验资料网址<input type="url" value={url} onChange={(e) => setUrl(e.target.value)} /></label>
    {url && <>
      <p className="small muted">提交后按完整观察窗口核验，请确认资料涵盖 {formatTime(forecast.definition.horizon_start)} 至 {formatTime(forecast.definition.deadline)}。</p>
      <label className="select-field">明确覆盖完整窗口的原文<input required value={quote} onChange={(e) => setQuote(e.target.value)} /></label>
      <label className="select-field">资料公开时间<input type="datetime-local" required value={published} onChange={(e) => setPublished(e.target.value)} /></label>
      <label className="select-field">正式观测值<input type="number" step="0.0001" required value={value} onChange={(e) => setValue(e.target.value)} /></label>
    </>}
    {forecast.reviews.length > 0 && <label><input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} /> 更正此前的有效资料清单</label>}
    {!url && <label><input type="checkbox" checked={unavailable} onChange={(e) => setUnavailable(e.target.checked)} /> 资料无法取得，申请标记为无法判定</label>}
    <button className="button" type="submit" disabled={action.busy}>保存核验记录</button>
    {!!action.error && <ErrorNotice title="结果核验失败" error={action.error} />}
  </form>;
}

export function BacktestPanel({ datasets }: { datasets: Dataset[] }) {
  const [id, setId] = useState("");
  const action = useForecastAction();
  const translations = useTranslations(id ? `/forecast-datasets/${id}` : "");
  const results = useResource(`backtests:${id}`, (signal) => id ? forecastApi.backtests(id, signal) : Promise.resolve([]));
  return <section className="card"><h2>历史回测</h2>
    <label className="select-field">回测数据集<select value={id} onChange={(e) => setId(e.target.value)}>
      <option value="">选择已导入数据集</option>{datasets.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
    </select></label>
    {id && <button type="button" className="button" disabled={action.busy} onClick={() => { void action.run(async (signal) => {
      await forecastApi.runBacktest(id, new Date().toISOString(), signal);
      if (!signal.aborted) results.reload();
    }); }}>按当前公开数据回测</button>}
    {!!action.error && <ErrorNotice title="回测失败" error={action.error} />}
    {results.loading ? <Loading text="正在读取回测…" /> : !!results.error && <ErrorNotice title="无法读取回测" error={results.error} retry={results.reload} />}
    {results.data?.map((item) => <details key={item.id} open>
      <summary>{formatTime(item.created_at)} · {item.scored_count} 个已评分 · {words.brier}（Brier Score） {item.mean_brier_score ?? "暂无"}</summary>
      <p>{item.is_demo ? "演示回测 · " : ""}{translateText(translations, item.interpretation)} · {item.model_version}</p>
      <ul className="claim-list">{item.rows.map((row) => <li key={row.case_id}>
        {row.case_id} · {probabilityText(row.estimate.probability)} · {row.outcome ? "达标" : "未达标"} · {words.brier}（Brier Score） {row.brier_score ?? "暂无"}
      </li>)}</ul>
    </details>)}
  </section>;
}
