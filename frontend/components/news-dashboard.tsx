"use client";

import Link from "next/link";
import { SourceFetchHistory } from "./source-provenance";
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { feedErrorText, newsDisplay, providerLabel } from "@/lib/i18n";
import { api } from "@/lib/api";
import { domainName } from "@/lib/world";
import { formatTime } from "@/lib/format";
import { useResource } from "@/lib/use-resource";
import type { DataMode, DemoResponse, IngestionResponse, NewsOut } from "@/lib/types";
import { ErrorNotice, KindLegend, Loading, OriginalLink, SourceLabel } from "./ui";

const PAGE_SIZE = 20;
const sourceHealthLabels = {
  pending: "尚未抓取",
  success: "抓取成功",
  rate_limited: "临时限流",
  network_error: "网络失败",
  upstream_error: "上游服务异常",
  unavailable: "暂时不可用",
};

function coolingDown(deadline?: string | null): boolean {
  return !!deadline && Date.parse(deadline) > Date.now();
}
const categoryLabels: Record<string, string> = {
  press_release: "新闻稿", news_story: "部门动态", software_release: "软件版本发布",
  ai_hot: "AI 精选热点", industry: "行业动态", research: "前沿研究", product: "产品发布", tip: "开发实践",
};
const domainOptions = [
  { value: "", label: "全部领域" },
  { value: "ai", label: "AI 科技" },
  { value: "macroeconomics", label: "宏观经济" },
  { value: "policy_regulation", label: "政策监管" },
  { value: "technology", label: "科技产业" },
];
const dataModes: { value: DataMode; label: string }[] = [
  { value: "live", label: "真实资讯" }, { value: "all", label: "全部内容" }, { value: "demo", label: "演示内容" },
];

export default function NewsDashboard() {
  const router = useRouter();
  const [mode, setMode] = useState<DataMode>("live");
  const [signalMode, setSignalMode] = useState<"high" | "all">("high");
  const [domain, setDomain] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [sourceKind, setSourceKind] = useState("");
  const [offset, setOffset] = useState(0);
  const sources = useResource("sources", api.sources);
  const status = useResource("status", api.status);
  const callsDisabled = status.data?.llm.zero_call_limit === true;
  const news = useResource(
    `news:${mode}:${signalMode}:${domain}:${searchQuery}:${sourceId}:${sourceKind}:${offset}`,
    (signal) => api.news({
      data_mode: mode,
      source_id: sourceId,
      scope: "all",
      order: "published",
      signal: mode === "demo" ? "all" : signalMode,
      ...(mode !== "demo" && signalMode === "high" ? { dedup: true } : {}),
      ...(domain ? { domain } : {}),
      ...(searchQuery ? { q: searchQuery } : {}),
      ...(sourceKind ? { source_kind: sourceKind } : {}),
      limit: PAGE_SIZE,
      offset,
    }, signal),
  );
  const [pending, setPending] = useState<string | null>(null);
  const [mutationError, setMutationError] = useState<{ error: unknown; retry: () => void } | null>(null);
  const [ingestion, setIngestion] = useState<IngestionResponse | null>(null);
  const [clockTick, setClockTick] = useState(0);
  const [demo, setDemo] = useState<DemoResponse | null>(null);
  const activeMutation = useRef<AbortController | null>(null);
  useEffect(() => () => activeMutation.current?.abort(), []);
  useEffect(() => {
    const now = Date.now();
    const deadlines = [...(sources.data ?? []), ...(ingestion?.results ?? [])]
      .map((item) => Date.parse(item.next_fetch_at ?? ""))
      .filter((time) => time > now);
    if (!deadlines.length) return;
    const timer = setTimeout(() => setClockTick((tick) => tick + 1), Math.min(Math.min(...deadlines) - now, 2_147_483_647));
    return () => clearTimeout(timer);
  }, [sources.data, ingestion, clockTick]);

  function retryBlocked(id: string) {
    const source = sources.data?.find((item) => item.id === id);
    const result = ingestion?.results.find((item) => item.source_id === id);
    return source?.enabled === false || coolingDown(source?.next_fetch_at) || coolingDown(result?.next_fetch_at);
  }

  async function mutate<T>(label: string, job: (signal: AbortSignal) => Promise<T>, done: (result: T) => void, retry: () => void) {
    if (activeMutation.current) return;
    const controller = new AbortController();
    activeMutation.current = controller;
    setPending(label);
    setMutationError(null);
    try {
      const result = await job(controller.signal);
      if (!controller.signal.aborted) done(result);
    } catch (error) {
      if (!controller.signal.aborted) setMutationError({ error, retry });
    } finally {
      if (activeMutation.current === controller) {
        activeMutation.current = null;
        if (!controller.signal.aborted) setPending(null);
      }
    }
  }

  function ingest(ids?: string[]) {
    if (ids?.some(retryBlocked)) return;
    setIngestion(null);
    void mutate("正在抓取资讯…", (signal) => api.ingest(ids, signal), (result) => {
      setIngestion(result);
      sources.reload();
      news.reload();
    }, () => ingest(ids));
  }

  function loadDemo() {
    void mutate("正在加载自编演示…", api.demo, (result) => {
      setDemo(result);
      setMode("demo");
      setSourceId("");
      setOffset(0);
      sources.reload();
      news.reload();
    }, loadDemo);
  }

  function analyze(item: NewsOut) {
    if (callsDisabled) return;
    void mutate(`正在分析：${newsDisplay(item).title}`, (signal) => api.analyze(item.id, signal), (event) => {
      router.push(`/events/${encodeURIComponent(event.id)}/analysis`);
    }, () => analyze(item));
  }

  const failedSources = ingestion?.results.filter((result) => result.status === "error") ?? [];
  const allCached = ingestion?.results.every((result) => result.status === "cached");
  const items = news.data?.items ?? [];
  const total = news.data?.total ?? 0;

  return (
    <div className="page-stack">
      <header className="page-heading">
        <div><p className="eyebrow">全球资讯</p><h1>资讯仪表盘</h1><p className="muted">从原始资讯出发，查看事件、证据与结构分析。</p></div>
        <button className="button button-primary" disabled={!!pending || (!!sourceId && retryBlocked(sourceId))} onClick={() => ingest(sourceId ? [sourceId] : undefined)}>{pending?.startsWith("正在抓取") ? "正在抓取…" : sourceId ? "抓取所选来源" : "抓取最新资讯"}</button>
      </header>

      <section className="status-strip" aria-label="工作台状态">
        <div><span className="small muted">当前范围</span><strong>跨领域资讯</strong><span className="small muted">事件分析、影响关系、假设与预测</span></div>
        <div><span className="small muted">来源接入</span><strong>{sources.data ? `${sources.data.filter((source) => source.enabled).length} 个已启用来源` : sources.loading ? "读取来源中…" : "来源状态不可用"}</strong><span className="small muted">手动抓取，不自动加载演示</span></div>
        <div><span className="small muted">分析服务</span><strong>{status.loading ? "检查配置中…" : !status.data ? "状态不可用" : callsDisabled ? "新模型调用已关闭" : status.data.llm.configured ? "模型已配置" : "模型未配置"}</strong><span className="small muted">{status.data?.llm.configured ? `${providerLabel(status.data.llm.provider)} / ${status.data.llm.model ?? "未提供模型名称"}` : "模型凭据仅由后端管理"}</span></div>
      </section>
      {!!status.error && <ErrorNotice error={status.error} retry={status.reload} title="无法读取服务状态" />}
      {callsDisabled && <div className="notice"><strong>本地模型调用上限为 0</strong><p>仍可阅读资讯、查看已有分析和加载自编演示。</p></div>}
      {status.data && !callsDisabled && !status.data.llm.configured && <div className="notice"><strong>尚未配置分析模型</strong><p>可以抓取和阅读真实资讯；生成结构分析需先由管理员配置后端模型。配置后可<button className="inline-button" onClick={status.reload}>重新检查状态</button>，不会自动使用演示结果。</p></div>}
      {pending && <Loading text={pending} />}
      {mutationError && <ErrorNotice error={mutationError.error} retry={pending ? undefined : mutationError.retry} />}
      {ingestion && <section className={`notice ${failedSources.length ? "notice-error" : "notice-success"}`} role={failedSources.length ? "alert" : "status"} aria-label="抓取结果">
        <strong>{failedSources.length ? `抓取完成，但 ${failedSources.length} 个来源失败` : allCached ? "抓取间隔内，沿用本地资讯" : "抓取完成"} · 新增 {ingestion.inserted} 条</strong>
        <ul className="result-list">{ingestion.results.map((result) => <li key={result.source_id}>
          <div>
            <strong>{result.source_name}：{result.status === "cached" ? "缓存" : result.status === "error" ? "失败" : "成功"}</strong>
            <p>{result.status === "cached" ? (result.error ? `沿用本地资料。上次抓取失败：${feedErrorText(result.error)}` : "沿用本地资料，本次无网络请求。") : result.status === "error" ? feedErrorText(result.error) : `新增 ${result.inserted} 条，跳过 ${result.skipped} 条`}</p>
            {result.next_fetch_at && <p className="small muted">最早再次连接：{formatTime(result.next_fetch_at)}</p>}
          </div>
          {result.status === "error" && <button className="button button-danger" disabled={!!pending || retryBlocked(result.source_id)} onClick={() => ingest([result.source_id])}>重试此来源</button>}
        </li>)}</ul>
      </section>}
      {demo && <div className="notice notice-demo" role="status"><strong>自编演示已加载</strong><p>{demo.message}</p><p>非实时资讯，非模型输出。</p><Link className="text-link" href={`/events/${encodeURIComponent(demo.event_id)}`}>查看演示事件 →</Link></div>}

      <div className="workspace-grid">
        <section className="news-panel card" aria-labelledby="news-heading">
          <div className="section-heading"><h2 id="news-heading">资讯列表</h2><button className="button button-quiet" onClick={news.reload} disabled={news.loading}>刷新列表</button></div>
          <div className="filters">
            <div className="segmented" role="group" aria-label="数据类型">{dataModes.map((item) => <button key={item.value} aria-pressed={mode === item.value} onClick={() => { setMode(item.value); setOffset(0); }}>{item.label}</button>)}</div>
            {mode !== "demo" && <div className="segmented" role="group" aria-label="信号强度">
              <button type="button" aria-pressed={signalMode === "high"} onClick={() => { setSignalMode("high"); setOffset(0); }}>高影响力精选</button>
              <button type="button" aria-pressed={signalMode === "all"} onClick={() => { setSignalMode("all"); setOffset(0); }}>全部资讯</button>
            </div>}
            <label className="select-field"><span>领域</span><select value={domain} onChange={(e) => { setDomain(e.target.value); setOffset(0); }}>
              {domainOptions.map((opt) => <option key={opt.value} value={opt.value}>{opt.label}</option>)}
            </select></label>
            <label className="select-field"><span>资讯来源</span><select value={sourceId} onChange={(event) => { setSourceId(event.target.value); setOffset(0); }} disabled={sources.loading}><option value="">全部来源</option>{sources.data?.filter((source) => source.adapter_type !== "release_archive" && source.adapter_type !== "curated_official").map((source) => <option value={source.id} key={source.id}>{source.name}{!source.enabled ? "（已停用）" : ""}</option>)}</select></label>
          </div>
          <div className="filters" style={{ marginTop: 12 }}>
            <label className="select-field"><span>来源类型</span><select value={sourceKind} onChange={(e) => { setSourceKind(e.target.value); setSourceId(""); setOffset(0); }}>
              <option value="">全部类型</option><option value="official">官方</option><option value="publisher">媒体 / 发布平台</option>
              <option value="research">研究 / 预印本</option><option value="community">社区</option><option value="index">热点聚合 / 索引</option>
            </select></label>
            <form className="actions" style={{ flex: 2, alignItems: "end" }} onSubmit={(e) => { e.preventDefault(); setSearchQuery(searchInput.trim()); setOffset(0); }}>
              <label className="select-field"><span>关键词搜索</span>
                <input
                  placeholder="搜索标题或摘要关键词，如 Claude、芯片、降息"
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                  style={{ height: 40, border: "1px solid #bbc8d8", borderRadius: 4, padding: "6px 10px", fontSize: 14 }}
                />
              </label>
              <button className="button" type="submit">搜索</button>
              {searchQuery && <button className="button button-quiet" type="button" onClick={() => { setSearchInput(""); setSearchQuery(""); setOffset(0); }}>清空</button>}
            </form>
          </div>
          <p className="small muted">按发布时间降序，发布时间未知的资讯置于末尾。{signalMode === "high" && mode !== "demo" ? "当前已自动过滤目录更新、补丁噪音和无摘要短讯。" : ""}</p>
          <p className="small muted list-caption">{mode === "demo" ? "仅显示已由用户主动加载的自编演示内容。" : mode === "all" ? "真实资讯与已加载的演示内容分别标记，不混淆来源。" : "来自 AIHOT 热点雷达与官方/权威信息源的真实资讯；抓取不等于独立核验。"}</p>
          {news.loading ? <Loading text="正在加载资讯列表…" /> : news.error ? <ErrorNotice error={news.error} retry={news.reload} title="资讯列表加载失败" /> : items.length === 0 ? <div className="empty-state"><h3>{offset > 0 ? "本页暂无资讯" : "当前筛选下暂无资讯"}</h3><p>{mode === "demo" ? "演示不会自动出现。如需了解结构，可使用右侧「加载自编演示」按钮。" : "尝试调整筛选，或点击「抓取最新资讯」获取来源内容。"}</p><button className="button" onClick={() => { setSourceId(""); setSourceKind(""); setDomain(""); setSearchInput(""); setSearchQuery(""); setSignalMode("all"); setOffset(0); news.reload(); }}>重置筛选并刷新</button></div> : <div className="news-list">{items.map((item) => <article className="news-item reader-card" key={item.id}>
            <div className="item-meta"><span className={item.is_demo ? "demo-label" : "live-label"}>{item.is_demo ? "自编演示 · 非模型" : "真实资讯"}</span><span>{item.source_name}</span><SourceLabel kind={item.source_kind} />{newsDisplay(item).label && <span>{newsDisplay(item).label}</span>}
              {!item.is_demo && <span>{item.verification_status === "official_source" ? (item.source_category === "software_release" ? "官方发布" : "官方公告") + " · 内容待独立核验" : "内容待核验"}</span>}
              {item.source_category && <span>{categoryLabels[item.source_category] ?? "其他资讯"}</span>}
              {!!item.related_sources?.length && <span className="live-label">已合并 {item.related_sources.length} 篇同题（{item.related_sources.slice(0, 2).join("、")}）</span>}
            </div>
            <h3><Link className="reader-card-title" href={`/news/${item.id}`}>{newsDisplay(item).title}</Link></h3>
            <p className="news-summary">{newsDisplay(item).summary || (item.summary ? "暂无可用中文摘要，详情页保留原文。" : "来源未提供可用摘要。")}</p>
            <div className="small muted time-line"><span>{item.source_category ? "首次发布" : "发布"} {formatTime(item.published_at)}</span>
              {item.source_updated_at && <span>来源更新 {formatTime(item.source_updated_at)}</span>}
              <span>抓取 {formatTime(item.fetched_at)}</span>
            </div>
            <div className="item-footer"><Link className="text-link" href={`/news/${item.id}`}>阅读详情 →</Link><span className="small muted">{domainName(item.domain)} · {item.analysis_state ?? (item.event_id ? "分析完成" : "尚未分析")}</span>{item.event_id ? <Link className="button" href={`/events/${encodeURIComponent(item.event_id)}`}>查看事件 →</Link> : item.is_demo ? <span className="small muted">演示未关联事件，不能调用模型</span> : <button className="button button-primary" disabled={!!pending || callsDisabled || !status.data?.llm.configured || sources.data?.find((source) => source.id === item.source_id)?.policy?.model_analysis === false || item.analysis_state === "正在分析"} onClick={() => analyze(item)}>分析这条资讯</button>}</div>

          </article>)}</div>}
          <nav className="pagination" aria-label="资讯分页"><span className="small muted">{news.data ? total ? `共 ${total} 条 · 第 ${Math.floor(offset / PAGE_SIZE) + 1} 页` : "共 0 条" : "等待列表数据"}</span><div className="actions"><button className="button" disabled={news.loading || offset === 0} onClick={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}>上一页</button><button className="button" disabled={news.loading || !news.data || offset + PAGE_SIZE >= total} onClick={() => setOffset((value) => value + PAGE_SIZE)}>下一页</button></div></nav>
        </section>

        <aside className="sidebar">
          <section className="card page-stack">
            <p className="eyebrow">快捷入口</p>
            <h2>推演与核验工作台</h2>
            <p className="small muted">点任意已分析事件的「查看事件 →」将进入全屏 Obsidian 风格无限因果沙盘。</p>
            <div className="actions">
              <Link className="button button-primary" href="/reviews">影响审核队列</Link>
              <Link className="button" href="/forecasts">预测与校准</Link>
            </div>
          </section>
          <details className="card" open={sources.data?.some((s) => s.enabled && s.last_status === "error") ?? false}>
            <summary className="text-link">来源状态（{sources.data ? `${sources.data.filter((s) => s.enabled).length} 个已启用` : "读取中"}）</summary>
            <div style={{ marginTop: 12 }}>
              <div className="section-heading"><h2 id="sources-heading">来源状态</h2><button className="button button-quiet" disabled={sources.loading} onClick={sources.reload}>刷新</button></div>
              <p className="small muted">官方来源说明发布主体，不代表内容已被独立核验。</p>
              {sources.loading ? <Loading text="读取来源…" /> : sources.error ? <ErrorNotice error={sources.error} retry={sources.reload} /> : !sources.data?.length ? <p className="empty-copy">暂无已接入来源。</p> : <ul className="source-list">{[...sources.data].filter((source) => source.adapter_type !== "release_archive" && source.adapter_type !== "curated_official").sort((a, b) => Number(b.enabled) - Number(a.enabled)).map((source) => <li key={source.id}>
                <div className="source-top"><strong>{source.name}</strong><span className={`small ${source.enabled && source.last_status === "error" ? "error-text" : "muted"}`}>{source.adapter_type === "editorial_reference" ? "编辑收录" : !source.enabled ? "已停用" : sourceHealthLabels[source.health ?? (source.last_status === "ok" ? "success" : source.last_status === "error" ? "unavailable" : "pending")]}</span></div>
                <div className="item-meta"><SourceLabel kind={source.source_kind} /><OriginalLink url={source.website_url}>来源网站</OriginalLink>{source.license_url && <OriginalLink url={source.license_url}>使用许可</OriginalLink>}</div><p className="small muted">最近尝试 {formatTime(source.last_fetched_at ?? null)}</p>
                <p className="small muted">最近成功 {formatTime(source.last_success_at ?? null)}</p>
                {source.adapter_type === "gdelt_doc" && <p className="small muted">单独选择后抓取。常规批次跳过此来源。</p>}
                {coolingDown(source.next_fetch_at) && <p className="small muted">可再次尝试 {formatTime(source.next_fetch_at ?? null)}</p>}
                {source.health === "rate_limited" && !source.next_fetch_at && <p className="small muted">冷却时间待确认</p>}
                {source.enabled && source.last_status === "error" && source.has_cached_news && <p className="small muted">已有资讯可阅读，本次更新失败。</p>}
                {source.enabled && source.last_status === "error" && <div className="source-error"><p>{feedErrorText(source.last_error)}</p><button className="button button-danger" disabled={!!pending || retryBlocked(source.id)} onClick={() => ingest([source.id])}>重试抓取</button></div>}
                <SourceFetchHistory key={source.last_fetched_at ?? source.id} sourceId={source.id} />
                {source.usage_notes && <details><summary>来源使用说明</summary><p className="small muted">{source.usage_notes}</p>
                  {source.policy && <p className="small muted">{source.policy.frequency} · 公开展示：{source.policy.public_display} · 商用：{source.policy.commercial_use}</p>}</details>}
              </li>)}</ul>}
            </div>
          </details>
          <details className="card demo-card">
            <summary className="text-link">自编演示与信息类别说明</summary>
            <div className="page-stack" style={{ marginTop: 12 }}>
              <div>
                <p className="eyebrow">仅用于了解结构</p>
                <h3>自编演示事件</h3>
                <p>主动加载一条自编事件及其结构分析。内容非实时、非模型输出，不会与真实资讯混为一谈。</p>
                <button className="button" style={{ marginTop: 8 }} onClick={loadDemo} disabled={!!pending || status.data?.demo_enabled === false}>加载自编演示</button>
                {status.data?.demo_enabled === false && <p className="small muted">后端已关闭演示加载。</p>}
              </div>
              <div><h3>信息类别</h3><KindLegend /><p className="small muted">类别表示表述性质，不是可信度评级。引用均应回到原文核对；推断与假设不等于事实。</p></div>
            </div>
          </details>
        </aside>
      </div>
    </div>
  );
}
