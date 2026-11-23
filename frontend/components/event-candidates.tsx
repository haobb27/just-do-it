"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";
import { request } from "@/lib/api";
import { relationNames, type LinkEndpoint } from "@/lib/event-links";
import { formatTime } from "@/lib/format";
import { useResource } from "@/lib/use-resource";
import { reviewNames as states } from "@/lib/world";
import { useZh } from "./translation-context";
import { ErrorNotice, Loading, OriginalLink } from "./ui";

const signals = {
  shared_entity: "同一主体", related_entity: "同名同类主体", topic: "共同主题", time: "日期先后",
  source_reference: "原文交叉引用", impact_object: "共同影响对象", recorded_path: "已有影响路径",
  duplicate_source: "疑似重复报道", direct_impact: "直接影响路径", indirect_impact: "间接影响路径",
} as const;
type Decision = Exclude<keyof typeof states, "pending">;
interface Candidate {
  id: string;
  source: LinkEndpoint;
  target: LinkEndpoint;
  source_url: string;
  target_url: string;
  source_title_zh?: string;
  target_title_zh?: string;
  status: keyof typeof states;
  relation_type: keyof typeof relationNames | "related_context";
  signals: { kind: keyof typeof signals; values: string[] }[];
  days_apart: number | null;
  chronology_basis?: "occurrence" | "publication";
  proposal?: { reasoning: string } | null;
  rule_version: string;
  event_link_id: string | null;
  reviews: { decision: Decision; reviewer: string; note: string; reviewed_at: string }[];
}

const PAGE_SIZE = 20;
export default function CandidatePanel({ eventId, onAccepted }: { eventId: string; onAccepted: () => void }) {
  const path = `/events/${encodeURIComponent(eventId)}/link-candidates`;
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [editing, setEditing] = useState<Candidate | null>(null);
  const results = useResource(`${path}:${offset}`, (signal) => request<Candidate[]>(`${path}?limit=${PAGE_SIZE}&offset=${offset}`, { signal }));
  const zh = useZh();

  async function act(route: string, body: object, after?: () => void) {
    setBusy(true);
    setError(null);
    try {
      await request(route, { method: "POST", body: JSON.stringify(body) });
      results.reload();
      after?.();
    } catch (err) { setError(err); }
    finally { setBusy(false); }
  }

  function review(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editing) return;
    const data = new FormData(event.currentTarget);
    const decision = data.get("decision");
    void act(`${path}/${editing.id}/review`, {
      decision, reviewer: data.get("reviewer"), note: data.get("note"), expected_reviews: editing.reviews.length,
    }, () => { setEditing(null); if (decision === "accepted") onAccepted(); });
  }

  return <section className="card" aria-labelledby="candidates-heading">
    <div className="section-heading"><h2 id="candidates-heading">候选关联</h2><button className="button" disabled={busy} onClick={() => void act(`${path}/discover`, {})}>发现相关事件</button></div>
    {!!error && <ErrorNotice title="候选操作失败" error={error} />}
    {results.loading ? <Loading text="正在读取候选关联…" /> : results.error ? <ErrorNotice title="无法读取候选关联" error={results.error} retry={results.reload} /> :
      results.data?.length ? <ul className="claim-list">{results.data.map((item) => {
        const other = item.source.id === eventId ? item.target : item.source;
        const title = (side: LinkEndpoint) =>
          (side.id === item.source.id ? item.source_title_zh : item.target_title_zh) ?? zh(side.title);
        return <li key={item.id} data-candidate-id={item.id}>
          <div className="item-meta"><strong>{states[item.status]}</strong><span>{item.relation_type === "related_context" ? "相关背景" : relationNames[item.relation_type]}</span>
            {item.days_apart !== null && <span>{item.chronology_basis === "occurrence" ? "发生日期" : "公布日期"}相隔 {item.days_apart} 天</span>}</div>
          <p><Link className="text-link" href={`/events/${other.id}`}>{title(other)}</Link></p>
          <details><summary>匹配依据与原文</summary>
            {item.proposal && <p>{item.proposal.reasoning}</p>}
            <ul className="plain-list small break-anywhere">{item.signals.map((signal) => <li key={signal.kind}>{signals[signal.kind]} · {signal.values.join("、")}</li>)}</ul>
            {[{ side: item.source, url: item.source_url }, { side: item.target, url: item.target_url }].map(({ side, url }) => <div key={side.id}>
              <p>{title(side)} · {side.published_on ?? "公布日期未知"} · <OriginalLink url={url}>查看原文</OriginalLink></p>
              {side.evidence.map((quote) => <div key={quote.id}><Link className="text-link" href={`/events/${side.id}/analysis#evidence-${quote.position + 1}`}>引用 [{quote.position + 1}]</Link><blockquote>{quote.quote}</blockquote></div>)}
            </div>)}
            <p className="small muted">规则版本 {item.rule_version}</p>
          </details>
          {item.reviews.length > 0 && <ul className="plain-list small">{item.reviews.map((entry, index) => <li key={index}>{states[entry.decision]} · {entry.reviewer} · {formatTime(entry.reviewed_at)}<p>{entry.note}</p></li>)}</ul>}
          {item.event_link_id && <a href={`#event-link-${item.event_link_id}`} className="text-link">查看正式关联</a>}
          {editing?.id === item.id ? <form className="page-stack" onSubmit={review}>
            <label className="select-field">审核决定<select name="decision" defaultValue={item.status === "pending" ? "accepted" : "rejected"}>
              {item.status === "pending" && <option value="accepted">接受关联</option>}
              <option value="rejected">拒绝关联</option><option value="insufficient_evidence">标为证据不足</option>
            </select></label>
            <label className="select-field">审核人<input name="reviewer" required maxLength={100} /></label>
            <label className="select-field">审核说明<textarea name="note" required maxLength={800} /></label>
            <div className="actions"><button className="button button-primary" disabled={busy}>保存审核</button><button type="button" className="button" onClick={() => setEditing(null)}>取消</button></div>
          </form> : !(item.status === "accepted" || item.status === "rejected") && <button className="button" disabled={busy} onClick={() => { setEditing(item); setError(null); }}>审核候选</button>}
        </li>;
      })}</ul> : <p className="muted">当前页没有候选关联。</p>}
    {(offset > 0 || results.data?.length === PAGE_SIZE) && <nav className="actions" aria-label="候选分页">
      <button className="button" disabled={offset === 0 || busy || results.loading} onClick={() => { setEditing(null); setOffset(offset - PAGE_SIZE); }}>上一页</button>
      <button className="button" disabled={busy || results.loading || results.data?.length !== PAGE_SIZE} onClick={() => { setEditing(null); setOffset(offset + PAGE_SIZE); }}>下一页</button>
    </nav>}
  </section>;
}
