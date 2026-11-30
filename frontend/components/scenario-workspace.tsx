"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { translateText } from "@/lib/i18n";
import { TranslationNotice, TranslationProvider, useTranslations, useZh } from "./translation-context";
import { relationNames } from "@/lib/event-links";
import { api } from "@/lib/api";
import { formatTime } from "@/lib/format";
import type { Disposition, Scenario, ScenarioCondition } from "@/lib/scenario-types";
import type { ImpactGraph } from "@/lib/types";
import { useResource } from "@/lib/use-resource";
import { DemoNotice, ErrorNotice, KindBadge, Loading, OriginalLink } from "./ui";

const categories: Record<Disposition, string> = {
  removed: "路径失效", recalculated: "重新计算", unresolved: "依据不足", unchanged: "保持原样", added: "新增关系",
};

export default function ScenarioWorkspace({ eventId, initialChange, branchId }: {
  eventId: string; initialChange?: string; branchId?: string;
}) {
  const router = useRouter();
  const eventPath = `/events/${encodeURIComponent(eventId)}`;
  const translations = useTranslations(eventPath);
  const zh = (value: string) => translateText(translations, value);
  const scenariosPath = `${eventPath}/scenarios`;
  const base = useResource(`scenario-workspace:${eventId}`, async (signal) => {
    const [graph, branches] = await Promise.all([api.impacts(eventId, signal), api.scenarios(eventId, signal)]);
    return { graph, branches };
  });
  const selected = useResource(`scenario:${eventId}:${branchId ?? "new"}`, (signal) => (
    branchId ? api.scenario(eventId, branchId, signal) : Promise.resolve(null)
  ));
  const graph = base.data?.graph;
  const branches = base.data?.branches ?? [];
  const branch = selected.data;
  const refresh = () => { base.reload(); selected.reload(); };

  return <TranslationProvider value={translations}><div className="page-stack">
    <nav className="breadcrumb" aria-label="面包屑"><Link href={eventPath}>事件详情</Link><span aria-hidden="true">/</span><span>假设推演</span></nav>
    <header className="page-heading"><div><h1>假设推演</h1>{graph && <p>{zh(graph.event_title)}</p>}</div></header>
    <TranslationNotice value={translations} />
    {graph?.is_demo && <DemoNotice />}
    {base.loading ? <Loading text="正在加载事件基线和分支…" /> : base.error || !graph ?
      <ErrorNotice error={base.error} title="无法加载假设工作台" retry={base.reload} /> : <>
      <section className="card">
        <div className="section-heading"><h2>假设分支</h2>{branchId && <Link className="text-link" href={scenariosPath}>新建假设</Link>}</div>
        {branches.length ? <ul className="plain-list">{branches.map((item) => <li key={item.id}>
          <Link className="text-link" aria-current={branchId === item.id ? "page" : undefined} href={`${scenariosPath}?branch=${item.id}`}>{zh(item.name)}</Link>
        </li>)}</ul> : <p className="muted">当前事件还没有已保存的分支。</p>}
      </section>
      {branchId ? (selected.loading ? <Loading text="正在读取假设分支…" /> : branch ? <>
        {branch.condition && <ScenarioForm key={`${branch.id}:${branch.revision}`} graph={branch.baseline.graph} branch={branch}
          onSave={refresh} onRemove={() => { base.reload(); router.replace(scenariosPath); }} />}
        <Link className="button" href={`${eventPath}/forecasts?scenario=${branch.id}`}>基于此假设创建预测</Link>
        <ScenarioComparison branch={branch} eventPath={eventPath} />
      </> : <ErrorNotice error={selected.error} title="无法打开假设分支" retry={selected.reload} />) : (
        graph.can_build ? <section className="card"><p>请先从事件详情整理影响关系，再创建假设。</p><Link className="text-link" href={eventPath}>返回事件详情</Link></section> :
          <ScenarioForm key={initialChange ?? "new"} graph={graph} initialChange={initialChange} onSave={(item) => {
            base.reload(); router.replace(`${scenariosPath}?branch=${item.id}`);
          }} />
      )}
    </>}
  </div></TranslationProvider>;
}

function ScenarioForm({ graph, initialChange, branch, onSave, onRemove }: {
  graph: ImpactGraph; initialChange?: string; branch?: Scenario;
  onSave: (result: Scenario) => void; onRemove?: () => void;
}) {
  const zh = useZh();
  const [name, setName] = useState(branch?.name ?? "");
  const [changeId, setChangeId] = useState(branch?.change_id ?? graph.changes.find((item) => item.id === initialChange)?.id ?? graph.changes[0]?.id ?? "");
  const [mode, setMode] = useState(branch?.condition?.kind === "timing" ? "date" : branch?.condition?.occurs ? "present" : "absent");
  const [date, setDate] = useState(branch?.condition?.kind === "timing" ? branch.condition.effective_on : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  async function run(task: (signal: AbortSignal) => Promise<void>) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setError(null);
    try { await task(controller.signal); }
    catch (err) { if (!controller.signal.aborted) setError(err); }
    finally {
      active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!name.trim() || !changeId || (mode === "date" && !date)) return;
    const condition: ScenarioCondition = mode === "date" ? { kind: "timing", effective_on: date } : { kind: "occurrence", occurs: mode === "present" };
    void run(async (signal) => {
      const result = branch ? await api.updateScenario(graph.event_id, branch.id, { name, condition, revision: branch.revision }, signal) :
        await api.createScenario(graph.event_id, { name, change_id: changeId, condition }, signal);
      if (!signal.aborted) onSave(result);
    });
  }

  function remove() {
    if (!branch || !window.confirm("删除这个假设分支？")) return;
    void run(async (signal) => {
      await api.archiveScenario(graph.event_id, branch.id, branch.revision, signal);
      if (!signal.aborted) onRemove?.();
    });
  }

  return <section className="card">
    <h2>{branch ? "编辑假设" : "创建假设"}</h2>
    {graph.changes.length === 0 ? <p className="muted">此事件需要先保存一项关键变化。</p> : <form className="page-stack" onSubmit={submit}>
      <label className="select-field">分支名称<input value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} /></label>
      <label className="select-field">关键变化<select value={changeId} onChange={(e) => setChangeId(e.target.value)} disabled={Boolean(branch)}>
        {graph.changes.map((item) => <option key={item.id} value={item.id}>{zh(item.description)}</option>)}
      </select></label>
      <label className="select-field">假设条件<select value={mode} onChange={(e) => setMode(e.target.value)}>
        <option value="absent">假设该变化未发生</option><option value="present">假设该变化仍发生</option><option value="date">改为指定日期</option>
      </select></label>
      {mode === "date" && <label className="select-field">假设日期<input required type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>}
      <div className="actions"><button className="button button-primary" disabled={busy || !name.trim()} type="submit">{busy ? "正在保存…" : branch ? "保存修改" : "创建并推演"}</button>
        {branch && <button className="button button-danger" disabled={busy} type="button" onClick={remove}>删除分支</button>}</div>
      {!!error && <ErrorNotice error={error} title="保存假设失败" />}
    </form>}
  </section>;
}

export function ScenarioComparison({ branch, eventPath }: { branch: Scenario; eventPath: string }) {
  const graph = branch.baseline.graph;
  const chosen = graph.changes.find((item) => item.id === branch.change_id);
  const relations = new Map(graph.impacts.map((item) => [item.id, item]));
  const zh = useZh();
  const sources = new Map(graph.evidence.map((item) => [item.id, item]));
  function describe(c: ScenarioCondition) {
    return c.kind === "timing" ? `假设发生日期 ${c.effective_on}` : c.occurs ? "假设该变化仍发生" : "假设该变化未发生";
  }

  function citations(ids: string[]) {
    return <div className="citation-links">{ids.map((id) => {
      const item = sources.get(id);
      return item ? <span className="item-meta" key={id}>
        <Link className="text-link" href={`${eventPath}/analysis#evidence-${item.position + 1}`}>引用 [{item.position + 1}]</Link>
        <OriginalLink url={item.url}>原始来源</OriginalLink>
      </span> : null;
    })}</div>;
  }

  return <section className="card" aria-label="基线和假设差异">
    <div className="section-heading"><h2>基线和假设差异</h2><span className="small muted">{branch.result.status === "computed" ? "规则计算完成" : "部分结果依据不足"}</span></div>
    <dl className="metadata">
      <div><dt>现实基线</dt><dd>{zh(chosen?.description ?? graph.event_title)}{chosen && <KindBadge kind={chosen.kind} />}</dd></div>
      {branch.original_condition && <div><dt>原始条件</dt><dd>{branch.original_condition.kind === "timing" ? "分析未记录变化发生日期" : "原分析纳入此变化"}</dd></div>}
      <div><dt>假设条件</dt><dd>{branch.condition ? describe(branch.condition) : <ul>{branch.conditions?.map(c =>
        <li key={c.condition_id}>{zh(graph.changes.find(item => item.id === c.change_id)?.description ?? c.change_id)} · {describe(c.condition)}</li>)}</ul>}</dd></div>
      <div><dt>原资讯发布时间</dt><dd>{formatTime(branch.baseline.event_published_at)}</dd></div>
      <div><dt>基线保存时间</dt><dd>{formatTime(branch.baseline.captured_at)}</dd></div>
      <div><dt>分支更新</dt><dd>{formatTime(branch.updated_at)} · 版本 {branch.revision}</dd></div>
    </dl>
    {branch.original_condition && citations(branch.original_condition.evidence_ids)}
    <p className="small muted">规则计算的是已保存路径在分支中的状态。原始引文与认知类别保留。</p>
    {!!branch.result.event_links?.length && <div>
      <h3>跨事件关联在此假设下</h3>
      <ul className="claim-list">{branch.result.event_links.map((item) => {
        const link = graph.event_links?.find((candidate) => candidate.id === item.link_id);
        if (!link) return null;
        return <li key={item.link_id}>
          <strong>{relationNames[link.relation_type]} · {item.disposition === "unresolved" ? "待推演" : categories[item.disposition]}</strong>
          <p>{zh(link.source.title)} / {zh(link.target.title)}</p>
          <p>{item.basis}</p>
          <Link className="text-link" href={`${eventPath}#event-link-${link.id}`}>查看原始关联与证据</Link>
        </li>;
      })}</ul>
    </div>}
    {(Object.keys(categories) as Disposition[]).map((category) => <details key={category} open={category !== "unchanged" && branch.result.counts[category] > 0}>
      <summary>{categories[category]} · {branch.result.counts[category]}</summary>
      <ul className="claim-list">{branch.result.changes.filter((row) => row.disposition === category).map((row) => {
        const original = relations.get(row.impact_id);
        return <li key={row.impact_id}>
          <strong>{original?.target}{original && <KindBadge kind={original.kind} />}</strong>
          <p className="small muted">基线路径 · {zh(original?.description ?? "")}</p><p>{zh(row.basis)}</p>
          <p className="small">已保留起点 {row.active_change_ids.length}/{row.change_ids.length} · 已失效上游 {row.removed_parent_ids.length}/{row.parent_ids.length}</p>
          {citations(row.evidence_ids)}
          <ul className="plain-list small muted">{row.uncertainties.map((note) => <li key={note}>{zh(note)}</li>)}</ul>
        </li>;
      })}</ul>
    </details>)}
  </section>;
}
