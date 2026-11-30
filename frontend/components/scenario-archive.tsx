"use client";

import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api";
import { formatTime } from "@/lib/format";
import { conditionLabel, type ScenarioVersion, type ScenarioSummary, type VersionSummary } from "@/lib/scenario-types";
import { useResource } from "@/lib/use-resource";
import { ErrorNotice, Loading, OriginalLink } from "./ui";
import ScenarioTitle from "./scenario-title";
import { categories } from "./scenario-workspace";
import { TranslationProvider, useTranslations, useZh } from "./translation-context";

type Mode = "history" | "compare";
type Choice = { id: string; rev: number };
const origins: Record<string, string> = { created: "首次保存", edited: "编辑保存", archived: "归档", migration: "迁移时快照" };

export default function ScenarioArchive({ eventId, mode, initialBranch, initialRevision }: {
  eventId: string; mode: Mode; initialBranch?: string; initialRevision?: string;
}) {
  const branches = useResource("branches:" + eventId, signal => api.scenarios(eventId, signal));
  const path = "/events/" + encodeURIComponent(eventId) + "/scenarios";
  const translations = useTranslations("/events/" + encodeURIComponent(eventId));
  return <TranslationProvider value={translations}><div className="page-stack scenario-workbench">
    <nav className="breadcrumb"><Link href={path + (initialBranch ? "?branch=" + encodeURIComponent(initialBranch) : "")}>假设工作台</Link><span>/</span>
      <span>{mode === "history" ? "版本历史" : "分支比较"}</span></nav>
    <header className="page-heading"><div><h1>{mode === "history" ? "版本历史" : "分支比较"}</h1>
      <p>{mode === "history" ? "按保存时间回看冻结的条件、证据与推演结果。" : "选择同一事件的假设分支，逐条比较条件与传播路径。"}</p></div></header>
    {branches.loading ? <Loading /> : branches.error || !branches.data ? <ErrorNotice error={branches.error} title="无法读取分支" retry={branches.reload}/> :
      mode === "history" && initialBranch ? <History eventId={eventId} id={initialBranch} initialRevision={initialRevision}/> :
        !branches.data.length ? <p>当前事件还没有已保存的分支。</p> : mode === "compare" ? <CompareBranches eventId={eventId} branches={branches.data}/> :
          <ul>{branches.data.map(b => <li key={b.id}><Link href={path + "/history?branch=" + b.id}>{b.name}</Link></li>)}</ul>}
  </div></TranslationProvider>;
}

function History({ eventId, id, initialRevision }: { eventId: string; id: string; initialRevision?: string }) {
  const list = useResource("history:" + eventId + id, async signal => {
    const rows = await api.scenarioVersions(id, signal);
    // The timeline URL is global. Check event ownership before rendering names, including archived branches.
    if (rows.length) await api.compareScenarios(eventId, rows[0], rows[0], signal);
    return [...rows].sort((a,b) => b.revision - a.revision);
  });
  const [selected, select] = useState(initialRevision ? Number(initialRevision) : 0);
  const [against, setAgainst] = useState(0);
  if (list.loading) return <Loading />;
  if (list.error || !list.data) return <ErrorNotice error={list.error} title="历史版本读取失败" retry={list.reload}/>;
  if (!list.data.length) return <p>此分支尚无保存快照。</p>;
  const version = selected ? list.data.find(s => s.revision === selected) : list.data[0];
  const other = list.data.find(s => s.revision === against && s !== version);
  return <><section className="card"><h2>保存时间线</h2><ol className="scenario-timeline">{list.data.map(s => <li key={s.version_id}>
    <button className="button" aria-pressed={s === version} onClick={() => select(s.revision)}>第 {s.revision} 版</button>
    <span>{formatTime(s.created_at)} · {origins[s.snapshot_origin] ?? "历史快照"} · {s.scenario_name}</span></li>)}</ol>
    {version && list.data.length > 1 && <label className="select-field">与另一个历史版本比较<select id="history-against" value={other?.revision ?? 0} onChange={e => setAgainst(Number(e.target.value))}>
      <option value={0}>仅查看选中版本</option>{list.data.filter(s => s !== version).map(s => <option key={s.version_id} value={s.revision}>第 {s.revision} 版</option>)}</select></label>}</section>
    {version ? <SnapshotPanel key={version.version_id + other?.version_id} eventId={eventId} picks={other ? [version, other] : [version]} /> :
      <p role="alert">未找到指定的历史版本，请从时间线选择。</p>}</>;
}

function CompareBranches({ eventId, branches }: { eventId: string; branches: ScenarioSummary[] }) {
  const choice = (b: ScenarioSummary): Choice => ({ id: b.id, rev: b.revision });
  const [slots, setSlots] = useState(() => branches.slice(0,2).map(choice));
  const options = useResource("choices:" + slots.map(s => s.id).join(","), signal => Promise.all(slots.map(s => api.scenarioVersions(s.id, signal))));
  const picks = slots.map((s,i) => options.data?.[i].find(v => v.revision === s.rev));
  return <><section className="card"><h2>选择比较对象</h2><div className="scenario-columns">{slots.map((s,i) => <div key={i}>
    <label className="select-field">分支 {i + 1}<select id={"compare-branch-" + i} value={s.id} onChange={e => {
      const next = branches.find(b => b.id === e.target.value);
      if (next) setSlots(items => items.map((v,j) => i === j ? choice(next) : v));
    }}>{branches.map(b => <option key={b.id} value={b.id} disabled={slots.some((v,j) => j !== i && v.id === b.id)}>{b.name}</option>)}</select></label>
    <label className="select-field">保存版本<select aria-label={"分支 " + (i+1) + " 的保存版本"} disabled={!options.data} value={s.rev}
      onChange={e => setSlots(items => items.map((v,j) => i === j ? { ...v, rev: Number(e.target.value) } : v))}>
      {options.data?.[i].map(v => <option key={v.version_id} value={v.revision}>第 {v.revision} 版</option>)}</select></label></div>)}</div>
    {slots.length === 2 && branches.length >= 3 && <button id="compare-add" className="button" onClick={() => {
      const next = branches.find(b => !slots.some(s => s.id === b.id)); if (next) setSlots([...slots, choice(next)]);
    }}>加入第三个分支</button>}
    {slots.length === 3 && <button className="button" onClick={() => setSlots(slots.slice(0,2))}>移除第三个比较对象</button>}
    {branches.length < 2 && <p>再保存一个独立分支即可比较。</p>}</section>
    {options.loading ? <Loading/> : options.error ? <ErrorNotice error={options.error} title="无法读取可比较版本" retry={options.reload}/> :
      picks.length >= 2 && picks.every((p): p is VersionSummary => !!p) ? <SnapshotPanel eventId={eventId} picks={picks}/> : null}
    </>;
}

function SnapshotPanel({ eventId, picks }: { eventId: string; picks: VersionSummary[] }) {
  const zh = useZh();
  const resource = useResource("snapshots:" + eventId + picks.map(p => p.version_id).join(","), async signal => {
    const [versions, pairs] = await Promise.all([
      Promise.all(picks.map(p => api.scenarioVersion(p.scenario_id, p.revision, signal))),
      Promise.all(picks.slice(1).map(p => api.compareScenarios(eventId, picks[0], p, signal))),
    ]);
    if (versions.some((v,i) => v.version_id !== picks[i].version_id || (v.baseline_snapshot && v.baseline_snapshot.graph.event_id !== eventId))
      || pairs.some((p,i) => p.left_version_id !== versions[0].version_id || p.right_version_id !== versions[i+1].version_id)) throw new Error("快照身份不一致");
    const pathIds = pairs.length ? pairs.flatMap(p => p.paths.map(row => row.impact_id)) : versions[0].result_snapshot?.changes.map(r => r.impact_id) ?? [];
    return { versions, pairs, ids: [...new Set(pathIds)] };
  });
  if (resource.loading) return <Loading text="正在读取保存快照…"/>;
  if (resource.error || !resource.data) return <ErrorNotice error={resource.error} title="读取保存快照失败" retry={resource.reload}/>;
  const { versions, pairs, ids } = resource.data;
  const first = versions[0];
  const equivalent = pairs.every(p => p.comparable);
  const graphs = versions.map(v => v.baseline_snapshot?.graph);
  return <div className="page-stack" id="saved-snapshots">
    {pairs.length > 0 && !equivalent && <p role="alert" className="notice">基线、规则或可用快照存在差异。请逐版阅读，无法将结果差异归因于条件。</p>}
    <section className="card"><h2>{versions.length === 1 ? "冻结现实基线" : "现实基线对照"}</h2>
      {(pairs.every(p => p.same_baseline) ? [first] : versions).map(v => <div key={v.version_id}>
        {v.baseline_snapshot ? <ScenarioTitle title={v.baseline_snapshot.graph.event_title}/> : <p>此版本缺少基线快照</p>}
        <ul>{v.baseline_snapshot?.graph.changes.map(c => <li key={c.id}>{zh(c.description)}</li>)}</ul>
        <small>{v.scenario_name} · {formatTime(v.baseline_snapshot?.captured_at ?? null)}</small></div>)}</section>
    <section className="card"><h2>{versions.length > 1 ? "条件组合与差异" : "保存的条件组合"}</h2><div className="scenario-columns">
      {versions.map(v => <VersionCard key={v.version_id} version={v} versions={versions}/>)}</div></section>
    <section className="card"><h2>传播路径与结果</h2>
      {!ids.length && <p>所选快照没有保存可展示的传播路径。</p>}
      {ids.map(id => {
        const impact = graphs.flatMap(g => g?.impacts ?? []).find(p => p.id === id);
        return <article className="scenario-path" key={id} data-impact={id}><h3>{zh(impact?.target ?? "未记录主体")}</h3>
          <p>{zh(impact?.description ?? "基线缺少路径描述")}</p><div className="scenario-columns">
          {versions.map(v => { const row = v.result_snapshot?.changes.find(r => r.impact_id === id);
            return <div key={v.version_id}><strong>{v.scenario_name} · 第 {v.revision} 版</strong>
              <p>{row ? categories[row.disposition] : "此版本未记录该路径"}</p>
              {row && <><p>{zh(row.basis)}</p>{(row.disposition === "unresolved" || !row.evidence_ids.length) && <p>证据不足，传播关系未确认，需要人工审核。</p>}
                {row.uncertainties.map(note => <p key={note}>{zh(note)}</p>)}
                {row.evidence_ids.map(eid => { const e = v.evidence_snapshot?.find(item => item.id === eid);
                  return e ? <details key={eid}><summary>证据 [{e.position+1}] · 查看原文</summary><blockquote>{e.quote}</blockquote><OriginalLink url={e.url}/></details> : <p key={eid}>缺少对应证据快照</p>; })}</>}
            </div>; })}</div></article>; })}
    </section></div>;
}

function VersionCard({ version: v, versions }: { version: ScenarioVersion; versions: ScenarioVersion[] }) {
  const zh = useZh();
  const graph = v.baseline_snapshot?.graph;
  return <article className="scenario-version"><h3>{v.scenario_name} · 第 {v.revision} 版</h3>
    <p className="small">{formatTime(v.created_at)} · 只读快照</p>
    <ol>{v.conditions_snapshot.map(c => {
      const label = conditionLabel(c.modified_value);
      const common = versions.every(other => other.conditions_snapshot.some(item => item.change_id === c.change_id && conditionLabel(item.modified_value) === label));
      return <li key={c.condition_id ?? c.change_id + c.modified_value.kind}>{zh(graph?.changes.find(x => x.id === c.change_id)?.description ?? "缺少变化描述")} · {label}
        {versions.length > 1 && <strong>（{common ? "共同条件" : "差异条件"}）</strong>}</li>; })}</ol>
    {!v.result_snapshot && <p>缺少历史推演结果。</p>}
    {v.result_snapshot?.event_links?.map(link => { const event = graph?.event_links?.find(e => e.id === link.link_id);
      return <p key={link.link_id}>{event ? zh(event.source.title) + " → " + zh(event.target.title) : "关联事件"} · {categories[link.disposition]} · {zh(link.basis)}</p>; })}
    <details><summary>版本依据</summary><p>规则版本 · {v.rules_version ?? "未保存"}</p><p>基线指纹 · {v.baseline_fingerprint ?? "未保存"}</p></details>
  </article>;
}
