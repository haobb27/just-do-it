"use client";

import { useId, useState } from "react";
import { request } from "@/lib/api";
import { useResource } from "@/lib/use-resource";
import type { ImpactGraph } from "@/lib/types";
import { ErrorNotice, Loading, OriginalLink } from "./ui";
import { useForecastAction } from "./forecast-detail";

export const decisionNames = {
  PENDING_REVIEW: "待人工审核", SUPPORTED: "证据支持", PARTIALLY_SUPPORTED: "部分支持",
  INSUFFICIENT_EVIDENCE: "依据不足", CONTRADICTED: "存在反证",
};
type Decision = keyof typeof decisionNames;
type State = {status: Decision; version: number; stale: boolean; eligible: boolean};
type Snapshot = {
  event_title: string; changes: {id: string; description: string; evidence_ids: string[]}[];
  path: {id: string; target: string; description: string; reasoning: string; evidence_ids: string[]; parent_ids: string[]; change_ids: string[]}[];
  evidence: {id: string; news_id: string; source: string; url: string; quote: string}[];
};
type Review = {status: Decision; reason: string; reviewer: string; reviewed_at: string; version: number; snapshot: Snapshot};
type Detail = State & {fingerprint: string; snapshot: Snapshot; history: Review[]};

export function useReviewStates(event: string) {
  return useResource(`review-states:${event}`, signal =>
    request<Record<string, State>>(`/events/${event}/impact-reviews`, {signal}));
}

function Evidence({snapshot}: {snapshot: Snapshot}) {
  const anchor = useId();
  const labels = new Map(snapshot.evidence.map((e, index) => [e.id, index + 1]));
  const upstream = new Map<string, Set<string>>();
  const changes = new Map(snapshot.changes.map(c => [c.id, c.evidence_ids]));
  // The snapshot stores parents before children. Only follow this node's explicit dependencies.
  const nodes = snapshot.path.map(node => {
    const inherited = new Set<string>();
    for (const id of node.change_ids) for (const ref of changes.get(id) ?? []) inherited.add(ref);
    for (const id of node.parent_ids) for (const ref of upstream.get(id) ?? []) inherited.add(ref);
    upstream.set(node.id, new Set([...inherited, ...node.evidence_ids]));
    return {node, indirect: [...inherited].filter(id => !node.evidence_ids.includes(id))};
  });
  function refs(ids: string[]) {
    return ids.length ? [...new Set(ids)].map(id => labels.has(id)
      ? <a key={id} className="text-link" href={`#${anchor}-${id}`}> [引文 {labels.get(id)}] </a>
      : <span key={id}> 引文缺失，当前快照无法定位。</span>) : "暂无对应引文";
  }
  return <>
    <p>起始事件 · {snapshot.event_title}</p>
    {snapshot.changes.map(c => <p key={c.id}>变化 · {c.description} {refs(c.evidence_ids)}</p>)}
    <ol>{nodes.map(({node, indirect}) => <li key={node.id}><details data-node-id={node.id}>
      <summary>{node.target} · {node.description}</summary>
      <p>{node.reasoning}</p>
      <p>本节点直接引用：{refs(node.evidence_ids)}</p>
      <p>上游间接证据：{refs(indirect)}</p>
    </details></li>)}</ol>
    {snapshot.evidence.map((e, i) => <article key={e.id} id={`${anchor}-${e.id}`} data-evidence-id={e.id} tabIndex={-1}>
      <strong>引文 {i + 1} · {e.source || "来源名称缺失"}</strong>
      {e.quote?.trim() ? <blockquote>{e.quote}</blockquote> : <p>该引文缺少原文片段。</p>}
      <p style={{overflowWrap: "anywhere"}}>原始 URL · <OriginalLink url={e.url}>{e.url}</OriginalLink></p>
      {e.news_id && <a className="text-link" href={`/news/${e.news_id}`}>查看资料版本</a>}
    </article>)}
  </>;
}

function ReviewForm({event, impact, reload}: {event: string; impact: string; reload: () => void}) {
  const path = `/events/${event}/impacts/${impact}/reviews`;
  const detail = useResource(path, signal => request<Detail>(path, {signal}));
  const action = useForecastAction();
  const [decision, setDecision] = useState<Decision>("PENDING_REVIEW");
  const [reason, setReason] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const data = detail.data;
  if (detail.loading) return <Loading text="正在读取路径和审核历史…" />;
  if (detail.error || !data) return <ErrorNotice title="读取审核详情失败" error={detail.error} retry={detail.reload} />;
  return <div className="page-stack">
    <Evidence snapshot={data.snapshot}/>
    <p>当前裁决 · {decisionNames[data.status]}{data.stale && "（证据已变化，需重新审核）"}</p>
    <form className="page-stack" onSubmit={e => {
      e.preventDefault();
      void action.run(async signal => {
        await request(path, {method: "POST", signal, body: JSON.stringify({decision, reason, reviewer, confirmed,
          expected_version: data.version, fingerprint: data.fingerprint})});
        setConfirmed(false); setReason(""); detail.reload(); reload();
      });
    }}>
      <label>审核结论<select value={decision} onChange={e => {setDecision(e.target.value as Decision); setConfirmed(false);}}>
        {Object.entries(decisionNames).map(([k,v]) => <option key={k} value={k}>{v}</option>)}
      </select></label>
      <label>审核人<input required maxLength={120} value={reviewer} onChange={e => setReviewer(e.target.value)}/></label>
      <label>审核理由<textarea required maxLength={2000} value={reason} onChange={e => setReason(e.target.value)}/></label>
      <label><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)}/>我已逐项核对原文并确认此裁决</label>
      <button className="button" disabled={!confirmed || !reason.trim() || !reviewer.trim() || action.busy}>保存人工审核</button>
      {!!action.error && <ErrorNotice title="保存审核失败" error={action.error} retry={detail.reload}/>}
    </form>
    <h4>审核历史</h4>{data.history.length === 0 && <p>暂无人工裁决。</p>}
    {data.history.map(r => <details key={r.version}><summary>第 {r.version} 版 · {decisionNames[r.status]} · {r.reviewer}</summary>
      <p>{new Date(r.reviewed_at).toLocaleString("zh-CN")} · {r.reason}</p><Evidence snapshot={r.snapshot}/></details>)}
  </div>;
}

export default function ImpactReviews({graph}: {graph: ImpactGraph}) {
  const list = useReviewStates(graph.event_id);
  const [selected, setSelected] = useState("");
  return <section aria-label="逐条影响审核"><h3>逐条影响审核</h3>
    {list.error ? <ErrorNotice title="读取审核列表失败" error={list.error} retry={list.reload}/> :
      graph.impacts.map(i => <div key={i.id}>
        <button className="button" onClick={() => setSelected(i.id === selected ? "" : i.id)}>
          {i.description} · {list.data?.[i.id] ? decisionNames[list.data[i.id].status] : "读取中"}</button>
        {selected === i.id && <ReviewForm event={graph.event_id} impact={i.id} reload={list.reload}/>}
      </div>)}
  </section>;
}
