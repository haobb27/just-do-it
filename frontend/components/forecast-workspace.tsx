"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { translateText } from "@/lib/i18n";
import { TranslationNotice, TranslationProvider, useTranslations, useZh } from "./translation-context";
import { relationNames } from "@/lib/event-links";
import { decisionNames, useReviewStates } from "./impact-reviews";
import { api } from "@/lib/api";
import { forecastApi, probabilityText, type Dataset, type Forecast, type ForecastCreate, type ForecastRule, type ForecastStatus } from "@/lib/forecast-api";
import type { Scenario } from "@/lib/scenario-types";
import type { ImpactGraph, SourceOut } from "@/lib/types";
import { useResource } from "@/lib/use-resource";
import ForecastDetail, { BacktestPanel, useForecastAction } from "./forecast-detail";
import { DemoNotice, ErrorNotice, Loading } from "./ui";

const statusNames: Record<ForecastStatus, string> = {
  draft: "草稿", pending_review: "待审核", simulation: "情景模拟", open: "正式发布", awaiting_review: "已到期 · 待核验", resolved: "已核验", undeterminable: "核验无法判定",
};

export default function ForecastWorkspace({ eventId, forecastId, scenarioId }: { eventId: string; forecastId?: string; scenarioId?: string }) {
  const router = useRouter();
  const eventPath = `/events/${encodeURIComponent(eventId)}`;
  const translations = useTranslations(eventPath);
  const zh = (value: string) => translateText(translations, value);
  const forecastPath = `${eventPath}/forecasts`;
  const base = useResource(`forecasts:${eventId}:${scenarioId ?? "baseline"}`, async (signal) => {
    const [graph, list, sources, scenario] = await Promise.all([
      api.impacts(eventId, signal), forecastApi.list(eventId, signal), api.sources(signal),
      scenarioId ? api.scenario(eventId, scenarioId, signal) : Promise.resolve(null),
    ]);
    const datasets = await forecastApi.datasets(graph.is_demo, signal);
    return { graph, list, sources, scenario, datasets };
  });
  const detail = useResource(`forecast:${forecastId ?? "new"}`, (signal) => forecastId ? forecastApi.get(eventId, forecastId, signal) : Promise.resolve(null));
  const data = base.data;

  return <TranslationProvider value={translations}><div className="page-stack">
    <nav className="breadcrumb" aria-label="面包屑"><Link href={eventPath}>事件详情</Link><span aria-hidden="true">/</span><span>可验证预测</span></nav>
    <header className="page-heading"><div><h1>可验证预测</h1>{data && <p>{zh(data.graph.event_title)}</p>}</div></header>
    <TranslationNotice value={translations} />
    {data?.graph.is_demo && <><DemoNotice /><p className="notice notice-demo">本页数据和概率仅用于演示。</p></>}
    {base.loading ? <Loading text="正在加载预测…" /> : base.error || !data ?
      <ErrorNotice title="无法加载预测" error={base.error} retry={base.reload} /> : <>
        <section className="card">
          <div className="section-heading"><h2>预测问题</h2>{forecastId && <Link className="text-link" href={forecastPath}>创建预测</Link>}</div>
          {data.list.length ? <ul className="claim-list">{data.list.map((item) => <li key={item.id}>
            <Link className="text-link" href={`${forecastPath}?forecast=${item.id}`} aria-current={forecastId === item.id ? "page" : undefined}>{zh(item.definition.question)}</Link>
            <p className="small muted">{item.definition.scenario ? "条件性预测" : "基线预测"} · {statusNames[item.status]} · {probabilityText(item.probability)}</p>
          </li>)}</ul> : <p className="muted">此事件暂无已保存的预测。</p>}
        </section>
        {forecastId ? (detail.loading ? <Loading text="正在读取预测历史…" /> : detail.data ?
          <ForecastDetail key={`${detail.data.id}:${detail.data.versions.length}:${detail.data.reviews.length}`} forecast={detail.data} graph={data.graph}
            datasets={data.datasets} eventPath={eventPath} onChange={() => { base.reload(); detail.reload(); }} /> :
          <ErrorNotice title="无法读取预测历史" error={detail.error} retry={detail.reload} />) :
          <ForecastForm key={scenarioId ?? "baseline"} graph={data.scenario?.baseline.graph ?? data.graph} sources={data.sources}
            scenario={data.scenario} datasets={data.datasets} onCreate={(forecast) => {
              base.reload(); router.replace(`${forecastPath}?forecast=${forecast.id}`);
            }} />}
        <DatasetImport onImport={base.reload} />
        <BacktestPanel datasets={data.datasets} />
      </>}
  </div></TranslationProvider>;
}

function ForecastForm({ graph, sources, scenario, datasets, onCreate }: {
  graph: ImpactGraph; sources: SourceOut[]; scenario: Scenario | null; datasets: Dataset[]; onCreate: (forecast: Forecast) => void;
}) {
  const zh = useZh();
  const matchingSources = sources.filter((item) => graph.world
    ? item.id === graph.world.source_id
    : item.adapter_type !== "curated_official" && item.source_kind === (graph.is_demo ? "demo" : "official"));
  const [source, setSource] = useState(matchingSources[0]?.id ?? "");
  const [impact, setImpact] = useState(graph.impacts[0]?.id ?? "");
  const states = useReviewStates(graph.event_id);
  const [intent, setIntent] = useState<NonNullable<ForecastCreate["intent"]>>("draft");
  const state = states.data?.[impact];
  const blocked = !state?.eligible || !!scenario && scenario.result.changes.find(c => c.impact_id === impact)?.disposition !== "unchanged";
  const [dataset, setDataset] = useState("");
  const [selectedLinks, setSelectedLinks] = useState<string[]>([]);
  const linkStates = new Map(scenario?.result.event_links?.map((item) => [item.link_id, item.disposition]));
  const [rule, setRule] = useState<ForecastRule>({ metric: "", unit: "次", threshold: "1", window_days: 30 });
  const action = useForecastAction();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const input: ForecastCreate = { impact_id: impact, scenario_id: scenario?.id ?? null, source_id: source, rule,
      intent, dataset_id: selectedLinks.length ? null : dataset || null,
      ...(selectedLinks.length ? { event_link_ids: selectedLinks } : {}),
    };
    void action.run(async (signal) => {
      const result = await forecastApi.create(graph.event_id, input, signal);
      if (!signal.aborted) onCreate(result);
    });
  }

  return <section className="card">
    <h2>创建预测</h2>
    {scenario && <p>条件性预测 · {zh(scenario.name)} · 版本 {scenario.revision}</p>}
    {!impact || !source ? <p>创建预测需要已保存的影响关系和适用的来源。</p> : <form className="page-stack" onSubmit={submit}>
      <label className="select-field">影响关系<select value={impact} onChange={(e) => setImpact(e.target.value)}>
        {graph.impacts.map((item) => <option value={item.id} key={item.id}>{zh(item.target)} · {zh(item.description)}</option>)}
      </select></label>
      <label className="select-field">结果来源<select value={source} onChange={(e) => { setSource(e.target.value); setDataset(""); }}>
        {matchingSources.map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}
      </select></label>
      <label className="select-field">观测指标<input required maxLength={120} value={rule.metric} onChange={(e) => setRule({ ...rule, metric: e.target.value })} /></label>
      <label className="select-field">单位<input required maxLength={30} value={rule.unit} onChange={(e) => setRule({ ...rule, unit: e.target.value })} /></label>
      <label className="select-field">达标阈值（大于或等于）<input required type="number" step="0.0001" value={rule.threshold} onChange={(e) => setRule({ ...rule, threshold: e.target.value })} /></label>
      <label className="select-field">观察天数<input required type="number" min="1" max="366" value={rule.window_days} onChange={(e) => setRule({ ...rule, window_days: Number(e.target.value) })} /></label>
      <p className="small muted">观察从下一个 UTC 自然日开始。历史数据集须与来源、指标、单位、阈值和观察天数一致。</p>
      {!!graph.event_links?.length && <fieldset>
        <legend>关联事件与证据</legend>
        {graph.event_links.map((link) => {
          const state = linkStates.get(link.id);
          const unavailable = state === "removed" || state === "unresolved";
          const other = link.source.id === graph.event_id ? link.target : link.source;
          return <div key={link.id}><label>
            <input type="checkbox" disabled={unavailable} checked={selectedLinks.includes(link.id)} onChange={(event) => {
              const checked = event.currentTarget.checked;
              setSelectedLinks((items) => checked ? [...items, link.id] : items.filter((item) => item !== link.id));
            }} /> {relationNames[link.relation_type]} · {zh(other.title)} {unavailable ? "（此分支暂不可引用）" : ""}
          </label></div>;
        })}
        {!!selectedLinks.length && <p className="small muted">关联会随预测保存。尚无适用的参考样本时，概率显示为证据不足。</p>}
      </fieldset>}
      {!scenario && !graph.world && !selectedLinks.length && <label className="select-field">历史参考数据集<select value={dataset} onChange={(e) => {
        const picked = datasets.find((item) => item.id === e.target.value);
        setDataset(e.target.value);
        if (picked) setRule(picked.rule);
      }}><option value="">暂无参考数据</option>{datasets.filter((item) => item.source_id === source).map((item) =>
        <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>}
      <label>保存方式<select value={intent} onChange={e => setIntent(e.target.value as typeof intent)}>
        <option value="draft">草稿</option><option value="pending_review">提交待审核</option>
        <option value="publish">{scenario ? "保存情景模拟" : "正式发布"}</option></select></label>
      <p>路径准入 · {state ? decisionNames[state.status] : "审核状态待核对"}{blocked ? "。当前不能发布，可保存草稿。" : "。发布时将再次核验全部依据。"}</p>
      {!!states.error && <ErrorNotice title="无法读取审核状态" error={states.error} retry={states.reload}/>}
      <button className="button button-primary" disabled={action.busy || intent === "publish" && blocked} type="submit">保存预测</button>
      {!!action.error && <ErrorNotice title="保存预测失败" error={action.error} />}
    </form>}
  </section>;
}

function DatasetImport({ onImport }: { onImport: () => void }) {
  const [input, setInput] = useState("");
  const action = useForecastAction();
  return <details className="card"><summary>导入已核对的历史数据集</summary>
    <form className="page-stack" onSubmit={(event) => {
      event.preventDefault();
      void action.run(async (signal) => {
        const body: unknown = JSON.parse(input);
        await forecastApi.register(body, signal);
        if (!signal.aborted) { setInput(""); onImport(); }
      });
    }}>
      <p className="small muted">JSON 需包含 name、source_id、is_demo、rule 和 cases。将参考案例与留出案例分别标为 reference 和 holdout，并记录官方链接、原文、指标值与公开时间。</p>
      <label className="select-field">数据集 JSON<textarea rows={5} required value={input} onChange={(e) => setInput(e.target.value)} /></label>
      <button className="button" disabled={action.busy} type="submit">导入数据集</button>
      {!!action.error && <ErrorNotice title="导入失败" error={action.error} />}
    </form>
  </details>;
}
