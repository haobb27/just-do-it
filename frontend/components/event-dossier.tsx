"use client";

import Link from "next/link";
import { useState } from "react";
import { request } from "@/lib/api";
import { formatTime } from "@/lib/format";
import { useResource } from "@/lib/use-resource";
import { domainName } from "@/lib/world";
import { DossierAnalysis } from "./dossier-analysis";
import { ErrorNotice, Loading, OriginalLink } from "./ui";

interface Article {
  title: string;
  summary: string;
  url: string;
  source: string;
  kind: string;
  published_at: string | null;
  publication_precision?: "day" | "timestamp";
  fetched_at: string;
}

interface DossierLink { id: string; title: string; summary_zh?: string | null }
interface Match {
  id: string;
  left_id: string;
  right_id: string;
  left: Article;
  right: Article;
  relation: string;
  status: "pending" | "confirmed" | "rejected";
  review_note: string | null;
  dossier_id: string | null;
  heading_terms: string[];
  summary_terms: string[];
  publication_gap_days: number | null;
  explicit_citation: boolean;
  common_claims?: { metric: string; unit: string; value: string }[];
  targets: DossierLink[];
}

export interface ArticleDossiers {
  dossiers: DossierLink[];
  candidates: Match[];
}

const relations: Record<string, string> = {
  same_event: "可能是同一事件", reprint: "可能转载同一材料",
  related_event: "主题相关，事件可能不同", shared_fact: "可能有部分共同事实",
};
const roles: Record<string, string> = {
  official_original: "官方原始发布", independent_media: "经审核的独立媒体报道",
  official_reprint: "官方材料转载", media_reprint: "媒体材料转载",
  independent_research: "研究来源", community_discussion: "社区讨论", unverified: "来源独立性待核实",
};
const metrics: Record<string, string> = {
  investment: "投资金额", funding: "融资金额", inflation_rate: "通胀率", interest_rate: "利率",
  accuracy: "准确率", reported_change: "报道的变化", reported_date: "报道提及的时间",
  attributed_statement: "来源声明", reported_actor: "来源提及的主体", occurrence_date: "事件发生日期",
};

function ReviewMatch({ match, onDone }: { match: Match; onDone: () => void }) {
  const [note, setNote] = useState("");
  const [target, setTarget] = useState("");
  const [media, setMedia] = useState<string[]>([]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const joinable = match.relation === "same_event" || match.relation === "reprint";
  async function submit(decision: "confirm" | "reject") {
    if (pending || note.trim().length < 4) return;
    setPending(true);
    setError(null);
    try {
      await request(`/dossiers/candidates/${match.id}/review`, {
        method: "POST",
        body: JSON.stringify({ decision, note, dossier_id: target || null, verified_media: decision === "confirm" ? media : [] }),
      });
      onDone();
    } catch (failure) { setError(failure); }
    finally { setPending(false); }
  }
  return <div className="page-stack">
    {joinable && match.targets.length > 0 && <label className="select-field"><span>目标档案</span>
      <select value={target} onChange={e => setTarget(e.target.value)}><option value="">{match.targets.length > 1 ? "请选择" : "按原始资讯归档"}</option>
        {match.targets.map(item => <option value={item.id} key={item.id}>{item.title}</option>)}</select>
    </label>}
    {match.relation === "same_event" && ([[match.left_id, match.left], [match.right_id, match.right]] as [string, Article][])
      .filter(([, row]) => ["media", "publisher"].includes(row.kind)).map(([id, row]) =>
        <label key={id}><input type="checkbox" checked={media.includes(id)}
          onChange={e => setMedia(e.target.checked ? [...media, id] : media.filter(item => item !== id))} /> 已核对 {row.source} 的独立采编材料</label>)}
    <label>审核依据<textarea value={note} onChange={e => setNote(e.target.value)} maxLength={1000} rows={2}
      style={{ width: "100%" }} placeholder="记录原文、转载或不同事件的依据" /></label>
    <div className="actions">
      {joinable && <button className="button button-primary" disabled={pending || note.trim().length < 4 || match.targets.length > 1 && !target}
        onClick={() => void submit("confirm")}>确认归档</button>}
      <button className="button" disabled={pending || note.trim().length < 4} onClick={() => void submit("reject")}>拒绝归并</button>
    </div>
    {!!error && <ErrorNotice error={error} />}
  </div>;
}

export function NewsDossiers({ id, data, reload, scanResult, onScan }: { id: string; data: ArticleDossiers;
  reload: () => void; scanResult?: string; onScan?: (result: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function scan() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const result = await request<{ scanned: number; inserted: number; reused: number }>("/dossiers/scan", { method: "POST" });
      onScan?.(`已检查 ${result.scanned} 条真实资讯，新增 ${result.inserted} 个候选，复用 ${result.reused} 个。`);
      reload();
    } catch (failure) { setError(failure); }
    finally { setBusy(false); }
  }
  return <section className="card page-stack" aria-labelledby="dossier-section-heading">
    <div className="section-heading"><h2 id="dossier-section-heading">多来源事件</h2>
      <button className="button button-quiet" disabled={busy} onClick={() => void scan()}>{busy ? "正在扫描…" : "扫描关联"}</button>
    </div>
    {scanResult && <p role="status">{scanResult}</p>}
    {!!error && <ErrorNotice error={error} />}
    {data.dossiers.length === 0 && <p className="muted">该资讯暂无已归档事件。</p>}
    {data.dossiers.map(dossier => <article key={dossier.id}>
      <h3><Link className="text-link" href={`/dossiers/${dossier.id}`}>{dossier.title} →</Link></h3>
      {dossier.summary_zh && <p>{dossier.summary_zh}</p>}
    </article>)}
    {data.candidates.length > 0 ? <><h3>关联候选</h3>{data.candidates.map(match => {
      const other = match.left_id === id ? match.right : match.left;
      const otherId = match.left_id === id ? match.right_id : match.left_id;
      return <details className="provenance-details" key={match.id}>
        <summary>{relations[match.relation]} · {match.status === "pending" ? "待审核" : match.status === "confirmed" ? "已归档" : "已拒绝"}</summary>
        <p><Link className="text-link" href={`/news/${otherId}`}>{other.title}</Link> · {other.source}</p>
        <OriginalLink url={other.url}>核对原文</OriginalLink>
        {other.summary && <blockquote>{other.summary}</blockquote>}
        {(match.heading_terms.length > 0 || match.summary_terms.length > 0) &&
          <p className="small muted">重合词项 {[...new Set([...match.heading_terms, ...match.summary_terms])].join("、")}</p>}
        {match.publication_gap_days !== null && <p className="small muted">发布时间相隔 {match.publication_gap_days} 天</p>}
        {!!match.common_claims?.length && <p className="small muted">相同的原文数值线索 {match.common_claims.map(x =>
          `${metrics[x.metric] ?? x.metric} ${x.value}${x.unit === "percent" ? "%" : ` ${x.unit}`}`).join("、")}</p>}
        {match.explicit_citation && <p className="small muted">已有资料包含对方原文链接</p>}
        {match.status === "pending" ? <ReviewMatch match={match} onDone={reload} /> : <p>审核依据 {match.review_note}</p>}
      </details>;
    })}</> : <p className="muted">暂无关联候选。</p>}
  </section>;
}

interface Observation {
  metric: string;
  unit: string;
  value: string;
  quote: string;
  news_id: string;
  source: string;
  url: string;
}
interface Comparison {
  metric: string;
  status: string;
  unit: string;
  explanation?: string;
  observations: Observation[];
}
interface Dossier extends DossierLink {
  category: string;
  original_title: string | null;
  entities: string[];
  occurred_at: string | null;
  first_seen_at: string;
  existing_event_id: string | null;
  independent_origins: number;
  confidence: string;
  sources: (Article & { news_id: string; role: string; added_at: string; reprint_of_id: string | null })[];
  observations: Observation[];
  editorial_brief?: { source_ids: string[]; common_fact: string; differences: string; note: string } | null;
  audit?: { id: string; kind: string; at: string; note: string; other_dossier_id: string | null }[];
  historical_evidence: { id: string; quote: string; url: string; status: string; kind: string }[];
  common: Comparison[];
  conflicts: Comparison[];
  history: { at: string; note: string; left_id: string; right_id: string }[];
}

function Observations({ items }: { items: Observation[] }) {
  return <ul className="clean-list">{items.map((item, index) => <li key={`${item.news_id}:${index}`}>
    <strong>{metrics[item.metric] ?? item.metric}</strong> · <OriginalLink url={item.url}>{item.source}</OriginalLink>
    {item.unit && <span> · {item.value} {item.unit === "percent" ? "%" : item.unit === "date" ? "" : item.unit}</span>}
    <blockquote lang="en">{item.quote}</blockquote>
  </li>)}</ul>;
}

const actions: Record<string, string> = { merge: "归档", split: "拆分", review: "审核", undo: "撤销", brief: "编辑简报" };

function publication(source: Article) {
  return source.publication_precision === "day" && source.published_at
    ? source.published_at.slice(0, 10) + "（仅公布日期）" : formatTime(source.published_at);
}

export default function EventDossier({ id }: { id: string }) {
  const path = `/dossiers/${encodeURIComponent(id)}`;
  const data = useResource(path, signal => request<Dossier>(path, { signal }));
  if (data.loading) return <Loading text="读取事件档案…" />;
  if (!data.data) return <ErrorNotice error={data.error} retry={data.reload} />;
  const d = data.data;
  const groups = [
    { title: "官方公告", matches: (role: string) => role === "official_original" },
    { title: "独立报道与研究", matches: (role: string) => ["independent_media", "independent_research"].includes(role) },
    { title: "转载与其他参考", matches: (role: string) => !["official_original", "independent_media", "independent_research"].includes(role) },
  ];
  const brief = d.editorial_brief;
  return <main className="page-stack reader break-anywhere" id="event-dossier">
    <nav className="breadcrumb"><Link href="/">资讯工作台</Link><span>/</span><Link href="/world">世界事件</Link></nav>
    <header className="event-heading">
      <p className="muted">{domainName(d.category)} · 事件档案</p>
      <h1>{d.title}</h1>
      {d.original_title && d.original_title !== d.title && <p className="muted">原始题名 · {d.original_title}</p>}
      <p className="body-copy">{d.summary_zh ? `中文简介 · ${d.summary_zh}` : "暂无可用中文简介，可查阅下方来源原文。"}</p>
      <p>发生日期 {d.occurred_at?.slice(0, 10) || "尚未核实"} · 首次发现 {formatTime(d.first_seen_at)}</p>
      {d.entities.length > 0 && <p>{d.existing_event_id ? "既有分析列出的主体" : "原文提及的主体"} {d.entities.join("、")}</p>}
      <div className="actions"><a className="text-link" href={`/api/v1/dossiers/${d.id}/m1-evidence`}>M1 证据清单 →</a></div>
      {d.existing_event_id && <Link className="text-link" href={`/events/${d.existing_event_id}`}>打开既有事件与影响分析 →</Link>}
    </header>
    <DossierAnalysis key={d.id} id={d.id} />
    <section className="card"><h2>来源与时间线</h2>
      <p>收录 {d.sources.length} 篇 · 可区分的来源 {d.independent_origins} 组
        · {d.confidence === "disputed" ? "有待核对的口径分歧" : d.confidence === "multiple_origins" ? "已有多组来源" : "交叉验证依据有限"}</p>
      {groups.map(group => {
        const members = d.sources.filter(row => group.matches(row.role));
        return members.length > 0 && <div key={group.title}><h3>{group.title}</h3>
          <ul className="clean-list">{members.map(row => <li key={row.news_id}>
        <Link className="text-link" href={`/news/${row.news_id}`}>{row.title}</Link>
        <p>{roles[row.role] ?? row.role} · <OriginalLink url={row.url}>{row.source}</OriginalLink></p>
        {row.reprint_of_id && <Link className="text-link" href={`/news/${row.reprint_of_id}`}>转载自这条资料 →</Link>}
        <p className="small muted">发布 {publication(row)} · 入档 {formatTime(row.added_at)}</p>
          </li>)}</ul></div>;
      })}
    </section>
    <section className="card"><h2>多来源一致的事实表述</h2>
      {brief && <article><p>{brief.common_fact}</p><ul className="clean-list">
        {d.sources.filter(row => brief.source_ids.includes(row.news_id)).map(row =>
          <li key={row.news_id}><OriginalLink url={row.url}>{row.source}</OriginalLink></li>)}
      </ul></article>}
      {d.common.length ? d.common.map((item, index) => <Observations key={index} items={item.observations} />)           : !brief && <p>暂无满足独立来源与同口径条件的共同表述。</p>}
    </section>
    <section className="card"><h2>分歧与待核实事项</h2>
      {brief?.differences && <p>{brief.differences}</p>}
      {d.conflicts.length ? d.conflicts.map((item, index) => <article key={index}>
        <p><strong>未核实</strong> · {item.explanation}</p><Observations items={item.observations} />
      </article>)         : !brief?.differences && <p>已提取的资料中暂无可自动比较的分歧。</p>}
    </section>
    <section className="card"><h2>原文证据</h2>
      {d.observations.length ? <Observations items={d.observations} /> : <p>尚无可从当前资料提取的结构化表述。</p>}
      {d.historical_evidence.length > 0 && <><h3>既有事件引用</h3><ul className="clean-list">{d.historical_evidence.map(e =>
        <li key={e.id}><blockquote>{e.quote}</blockquote><OriginalLink url={e.url}>证据原文</OriginalLink></li>
      )}</ul></>}
    </section>
    {!!d.audit?.length && <section className="card"><h2>事件历史变化</h2><ul className="clean-list">
      {d.audit.map(entry => <li key={entry.id}>{formatTime(entry.at)} · {actions[entry.kind]} · {entry.note}</li>)}
    </ul></section>}
    {!d.audit?.length && d.history.length > 0 && <section className="card"><h2>审核记录</h2><ul className="clean-list">
      {d.history.map(entry => <li key={`${entry.left_id}:${entry.right_id}`}>{formatTime(entry.at)} · {entry.note}</li>)}
    </ul></section>}
  </main>;
}
