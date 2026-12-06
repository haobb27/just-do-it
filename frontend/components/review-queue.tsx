"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";
import { request } from "@/lib/api";
import { forecastApi, type ReviewQueueItem } from "@/lib/forecast-api";
import { useResource } from "@/lib/use-resource";
import { decisionNames } from "./impact-reviews";
import { useForecastAction } from "./forecast-detail";
import { ErrorNotice, Loading, OriginalLink } from "./ui";

type ReviewDecision = "SUPPORTED" | "PARTIALLY_SUPPORTED" | "INSUFFICIENT_EVIDENCE" | "CONTRADICTED";

const PRESETS: { decision: ReviewDecision; label: string; template: string }[] = [
  { decision: "SUPPORTED", label: "证据支持", template: "已逐项核对原文与上游路径，现有官方证据足以支持该影响传导。" },
  { decision: "INSUFFICIENT_EVIDENCE", label: "依据不足", template: "原文缺少关键定量数据或因果测量，暂不足以支持发布预测。" },
  { decision: "PARTIALLY_SUPPORTED", label: "部分支持", template: "原文支持前半段事实，但对最终影响范围或幅度的支撑仍不完整。" },
  { decision: "CONTRADICTED", label: "存在反证", template: "原文表述或已核实资料与该影响推断相矛盾。" },
];

const DOMAIN_LABELS: Record<string, string> = {
  ai: "AI 科技",
  technology: "科技产业",
  macroeconomics: "宏观经济",
  policy: "政策监管",
  finance: "金融市场",
  geopolitics: "地缘政治",
  energy: "能源气候",
};

export default function ReviewQueueWorkspace() {
  const [statusFilter, setStatusFilter] = useState<"pending" | "reviewed" | "all">("pending");
  const [domain, setDomain] = useState("");
  const [reviewer, setReviewer] = useState("");
  const resource = useResource(
    `review-queue:${statusFilter}:${domain || "all"}`,
    (signal) => forecastApi.reviewQueue({ status: statusFilter, domain: domain || undefined }, signal),
  );
  const data = resource.data;

  return <div className="page-stack">
    <header className="page-heading">
      <div>
        <p className="eyebrow">M2 人工准入工作台</p>
        <h1>影响路径审核队列</h1>
        <p className="muted">集中核对所有真实事件的影响传导与原文引文。保持严格人工准入标准，逐条确认后方可进入 M4 正式预测。</p>
      </div>
      <Link className="button" href="/forecasts">前往预测中心</Link>
    </header>

    {data && <section className="status-strip" aria-label="审核队列统计">
      <div><span className="small muted">待审核 / 需复核</span><strong>{data.counts.pending} 条{data.counts.stale > 0 ? `（含 ${data.counts.stale} 条证据过期）` : ""}</strong></div>
      <div><span className="small muted">已通过（证据支持）</span><strong>{data.counts.supported} 条</strong></div>
      <div><span className="small muted">其他已审 / 路径总数</span><strong>{data.counts.other_reviewed} / {data.counts.total} 条</strong></div>
    </section>}

    <section className="card">
      <div className="filters">
        <div className="segmented" role="group" aria-label="按审核状态筛选">
          <button type="button" aria-pressed={statusFilter === "pending"} onClick={() => setStatusFilter("pending")}>待审核队列</button>
          <button type="button" aria-pressed={statusFilter === "reviewed"} onClick={() => setStatusFilter("reviewed")}>已审核</button>
          <button type="button" aria-pressed={statusFilter === "all"} onClick={() => setStatusFilter("all")}>全部路径</button>
        </div>
        <label className="select-field">领域筛选
          <select value={domain} onChange={(e) => setDomain(e.target.value)}>
            <option value="">全部领域</option>
            {Object.entries(DOMAIN_LABELS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
        </label>
        <label className="select-field">统一审核人署名
          <input
            placeholder="例如：项目审核员"
            maxLength={120}
            value={reviewer}
            onChange={(e) => setReviewer(e.target.value)}
            style={{ height: 40, border: "1px solid #bbc8d8", borderRadius: 4, padding: "6px 10px", fontSize: 14 }}
          />
        </label>
      </div>
    </section>

    {resource.loading ? <Loading text="正在加载影响审核队列…" /> : resource.error || !data ?
      <ErrorNotice title="无法加载影响审核队列" error={resource.error} retry={resource.reload} /> :
      data.items.length === 0 ? <section className="card"><p className="muted">当前筛选条件下没有需要处理的影响路径。</p></section> :
      <div className="page-stack">
        {data.items.map((item) => <ReviewQueueCard
          key={`${item.event_id}:${item.impact_id}:${item.version}`}
          item={item}
          defaultReviewer={reviewer}
          onReviewerChange={setReviewer}
          onSaved={resource.reload}
        />)}
      </div>}
  </div>;
}

function ReviewQueueCard({ item, defaultReviewer, onReviewerChange, onSaved }: {
  item: ReviewQueueItem;
  defaultReviewer: string;
  onReviewerChange: (name: string) => void;
  onSaved: () => void;
}) {
  const [decision, setDecision] = useState<ReviewDecision>(
    item.status === "PENDING_REVIEW" ? "SUPPORTED" : item.status,
  );
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const action = useForecastAction();

  function pickPreset(preset: typeof PRESETS[number]) {
    setDecision(preset.decision);
    setConfirmed(false);
    if (!reason.trim() || PRESETS.some((p) => p.template === reason.trim())) {
      setReason(preset.template);
    }
  }

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const path = `/events/${encodeURIComponent(item.event_id)}/impacts/${encodeURIComponent(item.impact_id)}/reviews`;
    void action.run(async (signal) => {
      await request(path, {
        method: "POST",
        signal,
        body: JSON.stringify({
          decision,
          reason: reason.trim(),
          reviewer: defaultReviewer.trim(),
          confirmed,
          expected_version: item.version,
          fingerprint: item.fingerprint,
        }),
      });
      setConfirmed(false);
      setReason("");
      onSaved();
    });
  }

  return <article className="card page-stack">
    <div className="section-heading">
      <div>
        <p className="small muted">{DOMAIN_LABELS[item.event_domain] ?? item.event_domain} · {item.level === "direct" ? "直接影响" : "间接传导"} · 当前状态：{decisionNames[item.status]}{item.stale ? "（证据已更新，须复核）" : ""}</p>
        <h2>{item.target} · {item.description}</h2>
        <p className="small muted">所属事件：<Link className="text-link" href={`/events/${item.event_id}`}>{item.event_title}</Link> · <Link className="text-link" href={`/events/${item.event_id}/forecasts`}>前往预测</Link></p>
      </div>
    </div>

    {item.reasoning && <p><strong>传导机制：</strong>{item.reasoning}</p>}

    {item.evidence_gaps.length > 0 && <div className="notice notice-demo">
      <strong>系统预检与证据缺口提示</strong>
      <ul className="plain-list small" style={{ marginTop: 6 }}>
        {item.evidence_gaps.map((gap, idx) => <li key={idx}>• {gap}</li>)}
      </ul>
    </div>}

    <details open={item.snapshot.evidence.length <= 2}>
      <summary className="text-link">查看原文引文（{item.snapshot.evidence.length} 条）与上游路径</summary>
      <div className="page-stack" style={{ marginTop: 12 }}>
        {item.snapshot.evidence.length === 0 ? <p className="small muted">该快照暂无绑定引文。</p> :
          item.snapshot.evidence.map((ev, i) => <div key={ev.id} className="notice">
            <strong>引文 {i + 1} · {ev.source || "来源未署名"}</strong>
            <blockquote style={{ margin: "8px 0", paddingLeft: 12, borderLeft: "2px solid #9ab0c9" }}>{ev.quote}</blockquote>
            <p className="small"><OriginalLink url={ev.url}>{ev.url}</OriginalLink>{ev.news_id ? <> · <Link className="text-link" href={`/news/${ev.news_id}`}>站内资料版本</Link></> : null}</p>
          </div>)}
      </div>
    </details>

    <form className="page-stack" onSubmit={submit}>
      <div className="actions" role="group" aria-label="快捷裁决预设">
        {PRESETS.map((preset) => <button
          key={preset.decision}
          type="button"
          className={decision === preset.decision ? "button button-primary" : "button"}
          onClick={() => pickPreset(preset)}
        >{preset.label}</button>)}
      </div>
      {!defaultReviewer.trim() && <label className="select-field">审核人署名
        <input
          required
          maxLength={120}
          placeholder="请输入审核人署名"
          value={defaultReviewer}
          onChange={(e) => onReviewerChange(e.target.value)}
          style={{ height: 40, border: "1px solid #bbc8d8", borderRadius: 4, padding: "6px 10px", fontSize: 14 }}
        />
      </label>}
      <label className="select-field">审核理由（可基于预设修改）
        <textarea
          required
          rows={2}
          maxLength={2000}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="说明现有原文是否足以支持该影响传导"
          style={{ border: "1px solid #bbc8d8", borderRadius: 4, padding: "8px 10px", fontSize: 14 }}
        />
      </label>
      <label className="small">
        <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} /> 我已逐项核对原文并确认此裁决（{decisionNames[decision]}）
      </label>
      <div className="actions">
        <button className="button button-primary" type="submit" disabled={!confirmed || !reason.trim() || !defaultReviewer.trim() || action.busy}>
          保存人工裁决
        </button>
      </div>
      {!!action.error && <ErrorNotice title="保存人工裁决失败" error={action.error} />}
    </form>
  </article>;
}
