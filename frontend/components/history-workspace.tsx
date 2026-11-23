"use client";

import { useState } from "react";
import { forecastApi, probabilityText } from "@/lib/forecast-api";
import { formatTime } from "@/lib/format";
import { translateText, words } from "@/lib/i18n";
import { TranslationNotice, useTranslations } from "./translation-context";
import { useResource } from "@/lib/use-resource";
import { ErrorNotice, Loading, OriginalLink } from "./ui";

export default function HistoryWorkspace() {
  const [selected, setSelected] = useState("");
  const datasets = useResource("archive-datasets", (signal) => forecastApi.datasets(false, signal));
  const archives = datasets.data?.filter((item) => item.archive) ?? [];
  const id = selected || archives[0]?.id;

  return <div className="page-stack">
    <header className="page-heading"><div><h1>AI 行业历史验证</h1><p className="muted">从官方发布档案重建历史观测窗口，查看留出案例与回测依据。</p></div></header>
    {datasets.loading ? <Loading text="正在读取历史数据集…" />
      : datasets.error ? <ErrorNotice error={datasets.error} retry={datasets.reload} />
      : !id ? <section className="card"><p>暂无已登记的官方历史档案。</p></section>
      : <>
        {archives.length > 1 && <label className="select-field">历史数据集<select value={id} onChange={(event) => setSelected(event.target.value)}>
          {archives.map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}
        </select></label>}
        <ArchiveDataset key={id} id={id} />
      </>}
  </div>;
}

function ArchiveDataset({ id }: { id: string }) {
  const translations = useTranslations(`/forecast-datasets/${id}`);
  const zh = (value: string) => translateText(translations, value);
  const resource = useResource(`archive:${id}`, async (signal) => {
    const [dataset, backtests] = await Promise.all([forecastApi.dataset(id, signal), forecastApi.backtests(id, signal)]);
    return { dataset, backtests };
  });
  if (resource.loading) return <Loading text="正在读取案例和回测结果…" />;
  if (resource.error) return <ErrorNotice error={resource.error} retry={resource.reload} />;
  if (!resource.data?.dataset.archive) return <p>未找到官方档案。</p>;
  const { dataset, backtests } = resource.data;
  const archive = resource.data.dataset.archive;
  const latest = backtests.find((result) => result.dataset_version === archive.version);
  return <>
    <section className="card">
      <h2>{zh(dataset.name)}</h2>
      <TranslationNotice value={translations} />
      <p className="live-label">已核对官方发布档案 · 事后历史回放</p>
      <p>{dataset.rule.window_days} 日内正式稳定版发布次数达到 {dataset.rule.threshold} 次？</p>
      <p>{archive.release_count} 条原始发布记录 · {archive.reference_count} 个参考窗口 · {archive.holdout_count} 个留出窗口</p>
      <p className="small muted">{zh(archive.availability_rule)}</p>
      <p className="small muted break-anywhere">版本 {archive.version} · 档案采集 {formatTime(archive.collected_at)}</p>
      <div className="actions"><OriginalLink url={archive.publisher_url}>发布方官方档案</OriginalLink><OriginalLink url={archive.source_url}>官方元数据接口</OriginalLink></div>
    </section>
    <section className="card">
      <h2>留出样本评分</h2>
      {latest ? <>
        <p><strong>{words.brier}（Brier Score） {latest.mean_brier_score ?? "暂无"}</strong> · 已评分 {latest.scored_count} 个窗口</p>
        {latest.baseline?.mean_brier_score && <p>固定 50% 基准的 {words.brier}（Brier Score） 为 <strong>{latest.baseline.mean_brier_score}</strong>，使用相同的 {latest.baseline.scored_count} 个可评分窗口。</p>}
        <p>方法为参考频率，模型版本 {latest.model_version}。得分为预测概率与实际二元结果的平方误差均值，越低越好。</p>
        <p className="small muted">{zh(latest.interpretation)} 回放截止 {formatTime(latest.cutoff)}。</p>
        <p className="small muted">参考窗口全达标或全未达标时，经验频率会显示 100% 或 0%，只表示这些历史样本的比例。</p>
      </> : <p>暂无回测评分。</p>}
    </section>
    <section className="card">
      <h2>历史案例</h2>
      {dataset.cases.map((item) => {
        const start = Date.parse(item.period_start);
        const end = Date.parse(item.period_end);
        const releases = dataset.archive_releases?.filter((release) => {
          const published = Date.parse(release.published_at);
          return published >= start && published < end;
        }) ?? [];
        const result = latest?.rows.find((row) => row.case_id === item.case_id);
        return <details key={item.case_id} id={item.case_id}>
          <summary>{item.role === "reference" ? "参考" : "留出"} · {formatTime(item.period_start)} 至 {formatTime(item.period_end)} · {item.value} 次发布</summary>
          <p className="small muted break-anywhere">{item.case_id} · 回放中可用 {formatTime(item.available_at)}</p>
          {result && <p>历史估计 {probabilityText(result.estimate.probability)}（{result.estimate.sample_count} 个参考窗口）· {result.outcome ? "达标" : "未达标"} · {words.brier}（Brier Score） {result.brier_score ?? "暂无"}</p>}
          {releases.length ? <ul className="claim-list">{releases.map((release) => <li key={release.id}>
            <OriginalLink url={release.html_url}>{release.tag_name} 官方原文</OriginalLink> · 官方发布 {formatTime(release.published_at)}
          </li>)}</ul> : <p>档案中此窗口无符合口径的发布记录。</p>}
        </details>;
      })}
    </section>
  </>;
}
