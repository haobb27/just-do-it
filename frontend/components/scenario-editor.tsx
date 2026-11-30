"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, ApiError } from "@/lib/api";
import { formatTime } from "@/lib/format";
import { conditionLabel, type ConditionInput, type Scenario, type ScenarioCondition } from "@/lib/scenario-types";
import type { ImpactGraph } from "@/lib/types";
import { useZh } from "./translation-context";
import ScenarioTitle from "./scenario-title";
import { ErrorNotice } from "./ui";

type Row = ConditionInput & { key: string };
function initialRows(graph: ImpactGraph, branch?: Scenario, selected?: string): Row[] {
  if (branch?.conditions?.length) return branch.conditions.map(c => ({ ...c, key: c.condition_id }));
  if (branch?.change_id && branch.condition) return [{ key: "legacy", change_id: branch.change_id, condition: branch.condition }];
  return [{ key: "first", change_id: graph.changes.find(c => c.id === selected)?.id ?? graph.changes[0]?.id ?? "", condition: { kind: "occurrence", occurs: false } }];
}

function issue(rows: Row[]) {
  if (!rows.length) return "至少添加一项条件。";
  const kinds = new Set<string>();
  const absent = new Set<string>();
  const dated = new Set<string>();
  for (const row of rows) {
    if (!row.change_id) return "请选择关键变化。";
    const key = row.change_id + ":" + row.condition.kind;
    if (kinds.has(key)) return "同一变化的同类条件重复，请修改或删除。";
    kinds.add(key);
    if (row.condition.kind === "timing") {
      if (!row.condition.effective_on) return "请填写假设日期。";
      dated.add(row.change_id);
    } else if (!row.condition.occurs) absent.add(row.change_id);
  }
  if ([...absent].some(id => dated.has(id))) return "同一变化不能同时设为未发生和指定日期。";
  return "";
}

export default function ScenarioEditor({ graph, initialChange, branch, onSave, onReload, onRemove }: {
  graph: ImpactGraph; initialChange?: string; branch?: Scenario;
  onSave: (result: Scenario) => void; onReload?: () => void; onRemove?: () => void;
}) {
  const zh = useZh();
  const [name, setName] = useState(branch?.name ?? "");
  const [rows, setRows] = useState(() => initialRows(graph, branch, initialChange));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const conflict = error instanceof ApiError && error.status === 409;
  const warning = issue(rows);
  function update(key: string, patch: Partial<ConditionInput>) {
    setRows(items => items.map(item => item.key === key ? { ...item, ...patch } : item));
  }
  async function run(action: (signal: AbortSignal) => Promise<void>) {
    if (request.current) return;
    const ctrl = new AbortController();
    request.current = ctrl;
    setBusy(true);
    setError(undefined);
    try { await action(ctrl.signal); } catch (err) { if (!ctrl.signal.aborted) setError(err); }
    finally { request.current = null; if (!ctrl.signal.aborted) setBusy(false); }
  }
  function save(event: FormEvent) {
    event.preventDefault();
    if (warning || conflict || !name.trim()) return;
    const input = { name: name.trim(), conditions: rows.map(({ change_id, condition_id, condition }) =>
      ({ change_id, ...(condition_id ? { condition_id } : {}), condition })) };
    void run(async signal => {
      const saved = branch ? await api.updateScenario(graph.event_id, branch.id, { ...input, expected_revision: branch.revision }, signal)
        : await api.createScenario(graph.event_id, input, signal);
      if (!signal.aborted) onSave(saved);
    });
  }
  function add() {
    const available = graph.changes.find(c => !rows.some(r => r.change_id === c.id));
    const change = available?.id ?? graph.changes[0].id;
    const condition: ScenarioCondition = rows.some(r => r.change_id === change && r.condition.kind === "occurrence")
      ? { kind: "timing", effective_on: "" } : { kind: "occurrence", occurs: false };
    setRows(items => [...items, { key: crypto.randomUUID(), change_id: change, condition }]);
  }
  return <section className="card scenario-editor"><div className="section-heading"><h2>{branch ? "编辑假设" : "创建假设"}</h2>
    {branch && <span>当前第 {branch.revision} 版</span>}</div>
    <details><summary>{branch ? "查看冻结现实基线" : "查看当前现实基线"}</summary><ScenarioTitle title={graph.event_title}/>
      <p>{branch ? "冻结时间 " + formatTime(branch.baseline.captured_at) : "首次保存时冻结以下现实基线。"}</p>
      <ul>{graph.changes.map(c => <li key={c.id}>{zh(c.description)}</li>)}</ul></details>
    {!graph.changes.length ? <p>此事件需要先保存关键变化。</p> : <form onSubmit={save}>
      <fieldset disabled={busy} className="scenario-fields">
        <label className="select-field">分支名称<input id="scenario-name" required maxLength={200} value={name} onChange={e => setName(e.target.value)} /></label>
        <p className="small muted">选择一个或多个变化，设定条件后一起保存。每次保存都会保留一个可回看的版本。</p>
        {rows.map((r, i) => <fieldset className="scenario-row" key={r.key} data-row={i}>
          <legend>条件 {i + 1}</legend>
          <label className="select-field">关键变化<select value={r.change_id} onChange={e => update(r.key, { change_id: e.target.value })}>
            {graph.changes.map((c,index) => <option key={c.id} value={c.id}>变化 {index+1} · {zh(c.description)}</option>)}</select></label>
          <label className="select-field">假设条件<select value={r.condition.kind === "timing" ? "date" : r.condition.occurs ? "present" : "absent"}
            onChange={e => update(r.key, { condition: e.target.value === "date" ? { kind: "timing", effective_on: "" } : { kind: "occurrence", occurs: e.target.value === "present" } })}>
            <option value="absent">未发生</option><option value="present">发生</option><option value="date">指定发生日期</option></select></label>
          {r.condition.kind === "timing" && <label className="select-field">假设日期<input type="date" required value={r.condition.effective_on}
            onChange={e => update(r.key, { condition: { kind: "timing", effective_on: e.target.value } })} /></label>}
          <p className="scenario-change-text">{zh(graph.changes.find(c => c.id === r.change_id)?.description ?? "未选变化")}</p>
          <button className="button" type="button" onClick={() => setRows(items => items.filter(item => item.key !== r.key))}>删除条件 {i + 1}</button>
        </fieldset>)}
        <button id="add-condition" type="button" className="button" onClick={add}>添加条件</button>
        <div className="scenario-preview"><h3>条件组合预览</h3><ol>{rows.map(r => <li key={r.key}>
          {zh(graph.changes.find(c => c.id === r.change_id)?.description ?? "未选变化")} · {conditionLabel(r.condition)}</li>)}</ol></div>
        {warning && <p role="status">{warning}</p>}
        <div className="actions"><button id="save-scenario" className="button button-primary" type="submit" disabled={!!warning || !name.trim() || conflict}>
          {busy ? "正在保存并推演…" : "保存并推演"}</button>
          {branch && <button className="button" type="button" onClick={() => {
            if (window.confirm("归档此分支并保留历史版本？")) void run(async signal => {
              await api.archiveScenario(graph.event_id, branch.id, branch.revision, signal); if (!signal.aborted) onRemove?.();
            });
          }}>归档分支</button>}</div>
      </fieldset>
      {conflict ? <div role="alert"><p>版本冲突。其他人已保存新版本，你的编辑仍保留在这里。</p>
        <button type="button" className="button" onClick={onReload}>放弃草稿并读取最新版本</button></div> :
        !!error && <ErrorNotice error={error} title="保存失败，已保留编辑内容" />}
    </form>}
  </section>;
}
