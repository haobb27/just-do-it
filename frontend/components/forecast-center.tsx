"use client";

import Link from "next/link";
import { useState } from "react";
import { forecastApi, probabilityText, type CalibrationBin, type ForecastStatus } from "@/lib/forecast-api";
import { formatTime } from "@/lib/format";
import { useResource } from "@/lib/use-resource";
import { ErrorNotice, Loading } from "./ui";

const STATUS_NAMES: Record<ForecastStatus, string> = {
  draft: "草稿",
  pending_review: "待审核",
  simulation: "情景模拟",
  open: "正式发布 · 观察中",
  awaiting_review: "已到期 · 待核验",
  resolved: "已核验",
  undeterminable: "核验无法判定",
};

const OUTCOME_NAMES: Record<string, string> = {
  occurred: "已达标",
  not_occurred: "未达标",
  uncertain: "待验证",
  undeterminable: "无法判定",
};

const DOMAIN_LABELS: Record<string, string> = {
  ai: "AI 科技",
  technology: "科技产业",
  macroeconomics: "宏观经济",
  policy: "政策监管",
  finance: "金融市场",
  geopolitics: "地缘政治",
  energy: "能源气候",
};

export default function ForecastCenterWorkspace() {
  const [statusFilter, setStatusFilter] = useState("");
  const [domain, setDomain] = useState("");
  const resource = useResource(
    `forecast-overview:${statusFilter || "all"}:${domain || "all"}`,
    (signal) => forecastApi.overview({ status: statusFilter || undefined, domain: domain || undefined }, signal),
  );
  const data = resource.data;

  return <div className="page-stack">
    <header className="page-heading">
      <div>
        <p className="eyebrow">M4 预测与校准中心</p>
        <h1>跨事件预测与准确率看板</h1>
        <p className="muted">集中跟踪全部真实预测、到期核验队列、分领域表现与布里尔分数校准曲线。</p>
      </div>
      <Link className="button" href="/reviews">前往影响审核队列</Link>
    </header>

    {resource.loading ? <Loading text="正在加载预测中心与校准数据…" /> : resource.error || !data ?
      <ErrorNotice title="无法加载预测中心" error={resource.error} retry={resource.reload} /> : <>
        <section className="status-strip" aria-label="预测核心指标">
          <div>
            <span className="small muted">观察中 / 情景模拟 / 草稿</span>
            <strong>{data.summary.open} 观察中 · {data.summary.simulation} 模拟 · {data.summary.draft} 草稿</strong>
          </div>
          <div>
            <span className="small muted">到期核验队列 / 已核验</span>
            <strong>{data.summary.awaiting_review} 条待核验 · {data.summary.resolved} 条已核验</strong>
          </div>
          <div>
            <span className="small muted">平均布里尔分数（越低越好）</span>
            <strong>
              {data.summary.mean_brier_score ?? "暂无评分样本"}
              {data.summary.baseline_50_brier_score ? `（50% 基准 ${data.summary.baseline_50_brier_score}）` : ""}
            </strong>
          </div>
        </section>

        <section className="card" aria-label="到期核验队列">
          <div className="section-heading">
            <h2>已到期 · 待核验队列（{data.due_queue.length}）</h2>
            <span className="small muted">按截止时间从早到晚排列</span>
          </div>
          {data.due_queue.length === 0 ?
            <p className="muted">当前没有已到期等待核验的预测。到达截止时间后的正式预测会自动进入此队列。</p> :
            <ul className="claim-list">
              {data.due_queue.map((item) => <li key={item.id}>
                <div className="section-heading">
                  <div>
                    <Link className="text-link" href={`/events/${item.event_id}/forecasts?forecast=${item.id}`}>{item.question}</Link>
                    <p className="small muted">
                      {DOMAIN_LABELS[item.event_domain] ?? item.event_domain} · 截止 {formatTime(item.deadline)} · {probabilityText(item.probability)} · 来源：{item.source_name}
                    </p>
                  </div>
                  <Link className="button button-primary" href={`/events/${item.event_id}/forecasts?forecast=${item.id}`}>录入官方核验</Link>
                </div>
              </li>)}
            </ul>}
        </section>

        <section className="workspace-grid" aria-label="校准与分领域统计">
          <div className="card event-main">
            <h2>概率校准曲线（事前已评分样本：{data.summary.scored_count}）</h2>
            <CalibrationChart bins={data.calibration_bins} />
            <div style={{ overflowX: "auto", marginTop: 16 }}>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
                <thead>
                  <tr style={{ borderBottom: "1px solid var(--line)", textAlign: "left", color: "var(--muted)" }}>
                    <th style={{ padding: "8px 6px" }}>概率区间</th>
                    <th style={{ padding: "8px 6px" }}>样本数</th>
                    <th style={{ padding: "8px 6px" }}>平均预测概率</th>
                    <th style={{ padding: "8px 6px" }}>实际达标频率</th>
                  </tr>
                </thead>
                <tbody>
                  {data.calibration_bins.map((bin) => <tr key={bin.label} style={{ borderBottom: "1px solid var(--line)" }}>
                    <td style={{ padding: "8px 6px" }}>{bin.label}</td>
                    <td style={{ padding: "8px 6px" }}>{bin.count}</td>
                    <td style={{ padding: "8px 6px" }}>{bin.avg_predicted !== null ? `${(Number(bin.avg_predicted) * 100).toFixed(1)}%` : "—"}</td>
                    <td style={{ padding: "8px 6px" }}>{bin.observed_rate !== null ? `${(Number(bin.observed_rate) * 100).toFixed(1)}%` : "—"}</td>
                  </tr>)}
                </tbody>
              </table>
            </div>
          </div>

          <aside className="card sidebar">
            <h2>分领域表现</h2>
            {data.by_domain.length === 0 ? <p className="muted">尚无真实预测记录。</p> :
              <ul className="claim-list">
                {data.by_domain.map((d) => <li key={d.domain}>
                  <strong>{DOMAIN_LABELS[d.domain] ?? d.domain}</strong>
                  <p className="small muted">总数 {d.total} · 观察中 {d.open} · 待核验 {d.awaiting_review} · 已核验 {d.resolved}</p>
                  <p className="small">平均 Brier：{d.mean_brier_score ?? "待样本"}</p>
                </li>)}
              </ul>}
          </aside>
        </section>

        <section className="card" aria-label="全部预测列表">
          <div className="section-heading"><h2>跨事件预测列表（{data.items.length}）</h2></div>
          <div className="filters" style={{ marginBottom: 16 }}>
            <label className="select-field">状态筛选
              <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
                <option value="">全部状态</option>
                <option value="open">正式发布 · 观察中</option>
                <option value="awaiting_review">已到期 · 待核验</option>
                <option value="resolved">已核验</option>
                <option value="simulation">情景模拟</option>
                <option value="draft">草稿与待审</option>
              </select>
            </label>
            <label className="select-field">领域筛选
              <select value={domain} onChange={(e) => setDomain(e.target.value)}>
                <option value="">全部领域</option>
                {Object.entries(DOMAIN_LABELS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
              </select>
            </label>
          </div>
          {data.items.length === 0 ? <p className="muted">当前筛选条件下暂无预测。</p> :
            <ul className="claim-list">
              {data.items.map((item) => <li key={item.id}>
                <Link className="text-link" href={`/events/${item.event_id}/forecasts?forecast=${item.id}`}>{item.question}</Link>
                <p className="small muted">
                  {DOMAIN_LABELS[item.event_domain] ?? item.event_domain} · {item.is_conditional ? `条件性预测（${item.scenario_name ?? "分支"} v${item.scenario_revision ?? "?"}）` : "基线预测"} · {STATUS_NAMES[item.status]} · {probabilityText(item.probability)}
                  {item.outcome ? ` · 核验结果：${OUTCOME_NAMES[item.outcome] ?? item.outcome}` : ""}
                  {item.brier_score !== null ? ` · Brier ${item.brier_score}` : ""}
                </p>
                <p className="small muted">
                  所属事件：<Link className="text-link" href={`/events/${item.event_id}`}>{item.event_title}</Link> · 截止：{formatTime(item.deadline)} · 版本数：{item.version_count}
                </p>
              </li>)}
            </ul>}
        </section>
      </>}
  </div>;
}

function CalibrationChart({ bins }: { bins: CalibrationBin[] }) {
  const populated = bins.filter((b) => b.count > 0 && b.avg_predicted !== null && b.observed_rate !== null);
  const size = 240;
  const pad = 28;
  const inner = size - pad * 2;
  const toX = (p: number) => pad + p * inner;
  const toY = (r: number) => size - pad - r * inner;

  return <div style={{ display: "flex", flexWrap: "wrap", gap: 16, alignItems: "center" }}>
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label="预测概率校准图" style={{ background: "#f8fafc", border: "1px solid var(--line)", borderRadius: 6 }}>
      <line x1={pad} y1={size - pad} x2={size - pad} y2={pad} stroke="#94a3b8" strokeDasharray="4 4" strokeWidth={1.5} />
      <line x1={pad} y1={size - pad} x2={size - pad} y2={size - pad} stroke="#64748b" />
      <line x1={pad} y1={pad} x2={pad} y2={size - pad} stroke="#64748b" />
      <text x={size / 2} y={size - 6} textAnchor="middle" fontSize="11" fill="#53647a">预测概率</text>
      <text x={10} y={size / 2} textAnchor="middle" fontSize="11" fill="#53647a" transform={`rotate(-90 10 ${size / 2})`}>实际发生率</text>
      {populated.map((b) => {
        const x = toX(Number(b.avg_predicted));
        const y = toY(Number(b.observed_rate));
        return <g key={b.label}>
          <circle cx={x} cy={y} r={Math.min(10, 4 + b.count)} fill="#177a86" fillOpacity={0.85} />
          <title>{`${b.label}: 预测 ${(Number(b.avg_predicted) * 100).toFixed(1)}%, 实际 ${(Number(b.observed_rate) * 100).toFixed(1)}% (n=${b.count})`}</title>
        </g>;
      })}
    </svg>
    <p className="small muted" style={{ flex: "1 1 220px" }}>
      {populated.length === 0
        ? "暂无已到期核验并给出概率的真实预测。完成到期核验后，各区间散点将自动绘制并与虚线（完美校准线）对照。"
        : `已绘制 ${populated.length} 个非空概率区间。散点越贴近虚线对角线，说明概率校准越准确。`}
    </p>
  </div>;
}
