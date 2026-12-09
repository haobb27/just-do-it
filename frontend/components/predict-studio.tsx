"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, errorMessage } from "@/lib/api";
import { forecastApi } from "@/lib/forecast-api";
import { safeUrl } from "@/lib/format";
import type { AnalysisResponse, EventOut, ImpactGraph, NewsOut } from "@/lib/types";
import type { ForecastSummary } from "@/lib/forecast-api";
import { v2Api, type DossierListItem } from "@/lib/v2-api";
import Lens3DCanvas, { type LensEdge, type LensNode } from "./lens-3d-canvas";

type PickerTab = "analyzed" | "dossiers" | "all_news";

function spreadPositions(count: number, spanY: number): number[] {
  if (count <= 0) return [];
  if (count === 1) return [0];
  return Array.from({ length: count }, (_, i) => -spanY / 2 + (spanY * i) / (count - 1));
}

function buildLensGraph(
  event: EventOut | null,
  analysis: AnalysisResponse | null,
  graph: ImpactGraph | null,
  forecasts: ForecastSummary[],
  previewDossier: DossierListItem | null,
  previewNews: NewsOut | null,
): { nodes: LensNode[]; edges: LensEdge[] } {
  const nodes: LensNode[] = [];
  const edges: LensEdge[] = [];

  // Mode A: Analyzed Event -> full 3D convergence-to-branching topology!
  if (event && graph) {
    // 1. Center Nexus Sphere
    nodes.push({
      id: "nexus",
      label: event.title,
      subtitle: "核心事件透镜",
      kind: "nexus",
      layer: 0,
      x: 0,
      y: 0,
      z: 0,
      radius: 17,
      eventId: event.id,
    });

    // 2. Left Outer Layer (-2): Evidence / Multi-source spheres
    const citations = analysis?.dossier_citations || [];
    const sourceItems =
      citations.length > 0
        ? citations.slice(0, 6).map((c, idx) => ({
            id: `src-${idx}`,
            label: c.source_name,
            subtitle: c.role === "official_original" ? "一手官方" : "交叉来源",
            quote: analysis?.evidence[c.position]?.quote || "",
            url: analysis?.evidence[c.position]?.url || "",
          }))
        : (analysis?.evidence || []).slice(0, 5).map((ev, idx) => ({
            id: `src-${idx}`,
            label: idx === 0 ? event.news.source_name : `证据摘录 #${idx + 1}`,
            subtitle: ev.kind === "official_statement" ? "官方原文" : "情报引文",
            quote: ev.quote,
            url: ev.url,
          }));

    const srcYs = spreadPositions(sourceItems.length, Math.min(260, Math.max(90, sourceItems.length * 64)));
    sourceItems.forEach((s, i) => {
      nodes.push({
        id: s.id,
        label: s.label,
        subtitle: s.subtitle,
        kind: "source",
        layer: -2,
        x: -285,
        y: srcYs[i],
        z: i % 2 === 0 ? 52 : -48,
        radius: 8,
        url: s.url,
        meta: { quote: s.quote, subtitle: s.subtitle },
      });
      edges.push({ from: s.id, to: "nexus" });
    });

    // 3. Left Inner Layer (-1): Prior Historical Event spheres
    const priors = (event.prior_events || []).slice(0, 4);
    const priorYs = spreadPositions(priors.length, Math.min(240, Math.max(100, priors.length * 76)));
    priors.forEach((p, i) => {
      const pid = `hist-${p.event_id}`;
      nodes.push({
        id: pid,
        label: p.title,
        subtitle: p.date ? `历史 · ${p.date}` : "历史前序事件",
        kind: "history",
        layer: -1,
        x: -162,
        y: priorYs[i] + (priors.length === 1 ? -76 : 0),
        z: i % 2 === 0 ? -62 : 58,
        radius: 6.5,
        eventId: p.event_id,
        meta: { summary: p.summary, date: p.date, entities: p.entities, matched_terms: p.matched_terms },
      });
      edges.push({ from: pid, to: "nexus" });
    });

    // 4. Right Layer (+1 & +2): Direct 1st-order & Indirect 2nd/3rd-order impact spheres
    const direct = graph.impacts.filter((imp) => imp.parent_ids.length === 0);
    const indirect = graph.impacts.filter((imp) => imp.parent_ids.length > 0);

    // Order direct impacts vertically: positive -> mixed/unknown -> negative
    const dirRank = (d: string) => (d === "positive" ? 0 : d === "negative" ? 2 : 1);
    const sortedDirect = [...direct].sort((a, b) => dirRank(a.direction) - dirRank(b.direction));
    const directYs = spreadPositions(sortedDirect.length, Math.min(270, Math.max(95, sortedDirect.length * 72)));
    const impactPos = new Map<string, { x: number; y: number; z: number }>();

    sortedDirect.forEach((imp, i) => {
      const kind =
        imp.direction === "positive" ? "branch_pos" : imp.direction === "negative" ? "branch_neg" : "branch_mix";
      const pos = { x: 162, y: directYs[i], z: i % 2 === 0 ? 48 : -44 };
      impactPos.set(imp.id, pos);
      const nid = `imp-${imp.id}`;
      nodes.push({
        id: nid,
        label: imp.target,
        subtitle: imp.direction === "positive" ? "一阶 · 正向" : imp.direction === "negative" ? "一阶 · 承压" : "一阶 · 博弈",
        kind,
        layer: 1,
        ...pos,
        radius: 9.5,
        impactId: imp.id,
        meta: { impact: imp },
      });
      edges.push({ from: "nexus", to: nid });
    });

    // Place 2nd/3rd-order indirect impacts radiating outward from their first parent
    const childBuckets = new Map<string, typeof indirect>();
    for (const imp of indirect) {
      const pid = imp.parent_ids[0];
      if (!childBuckets.has(pid)) childBuckets.set(pid, []);
      childBuckets.get(pid)!.push(imp);
    }

    let orphanIdx = 0;
    for (const [parentId, children] of childBuckets.entries()) {
      const parentPos = impactPos.get(parentId) || { x: 162, y: (orphanIdx++ - 1) * 70, z: 0 };
      const offsets = spreadPositions(children.length, Math.min(130, children.length * 56));
      children.forEach((imp, idx) => {
        const kind =
          imp.direction === "positive" ? "branch_pos" : imp.direction === "negative" ? "branch_neg" : "branch_mix";
        const pos = {
          x: parentPos.x + 135,
          y: Math.max(-185, Math.min(185, parentPos.y + offsets[idx])),
          z: parentPos.z + (idx % 2 === 0 ? 55 : -55),
        };
        impactPos.set(imp.id, pos);
        const nid = `imp-${imp.id}`;
        nodes.push({
          id: nid,
          label: imp.target,
          subtitle: "二阶深挖支线",
          kind,
          layer: 2,
          ...pos,
          radius: 7.5,
          impactId: imp.id,
          meta: { impact: imp },
        });
        edges.push({ from: `imp-${parentId}`, to: nid });
      });
    }

    // 5. Terminal Layer (+3): Verifiable M4 Forecast Beacon spheres
    forecasts.slice(0, 6).forEach((fc, idx) => {
      const parentPos = impactPos.get(fc.definition.impact_id) || { x: 240, y: (idx - 1) * 65, z: 20 };
      const fid = `fc-${fc.id}`;
      nodes.push({
        id: fid,
        label: fc.definition.rule.metric,
        subtitle: `M4 预测 · ${fc.status}`,
        kind: "forecast",
        layer: 3,
        x: Math.min(395, parentPos.x + 115),
        y: Math.max(-175, Math.min(175, parentPos.y + (idx % 2 === 0 ? -24 : 24))),
        z: parentPos.z * 0.5 + (idx % 2 === 0 ? 30 : -30),
        radius: 6.5,
        forecastId: fc.id,
        impactId: fc.definition.impact_id,
        meta: { forecast: fc },
      });
      if (impactPos.has(fc.definition.impact_id)) {
        edges.push({ from: `imp-${fc.definition.impact_id}`, to: fid });
      } else {
        edges.push({ from: "nexus", to: fid });
      }
    });

    return { nodes, edges };
  }

  // Mode B: Unanalyzed Multi-Source Dossier preview (source spheres converging into translucent waiting lens!)
  if (previewDossier) {
    nodes.push({
      id: "nexus",
      label: previewDossier.title,
      subtitle: "待多源深度推演",
      kind: "nexus",
      layer: 0,
      x: 0,
      y: 0,
      z: 0,
      radius: 16,
    });
    const srcs = previewDossier.sources_preview.slice(0, 6);
    const ys = spreadPositions(srcs.length, Math.min(240, Math.max(90, srcs.length * 64)));
    srcs.forEach((s, i) => {
      const sid = `dsrc-${s.news_id}`;
      nodes.push({
        id: sid,
        label: s.source,
        subtitle: s.has_page_excerpt ? "已抓一手原文" : s.role,
        kind: "source",
        layer: -2,
        x: -250,
        y: ys[i],
        z: i % 2 === 0 ? 46 : -46,
        radius: 8,
        url: s.url,
        meta: { quote: s.url, subtitle: s.source },
      });
      edges.push({ from: sid, to: "nexus" });
    });
    // Placeholder future horizon rays
    ["待折射正向支线", "待折射博弈支线", "待折射承压支线"].forEach((lbl, i) => {
      const pid = `ghost-${i}`;
      nodes.push({
        id: pid,
        label: lbl,
        subtitle: "点击顶部启动推演",
        kind: "history",
        layer: 1,
        x: 190,
        y: (i - 1) * 78,
        z: i === 1 ? -35 : 35,
        radius: 5.5,
      });
      edges.push({ from: "nexus", to: pid, dashed: true });
    });
    return { nodes, edges };
  }

  // Mode C: Unanalyzed single NewsItem preview
  if (previewNews) {
    nodes.push({
      id: "nexus",
      label: previewNews.translation?.title_zh || previewNews.title,
      subtitle: "待启动 3D 因果推演",
      kind: "nexus",
      layer: 0,
      x: 0,
      y: 0,
      z: 0,
      radius: 16,
    });
    nodes.push({
      id: "src-single",
      label: previewNews.source_name,
      subtitle: "原始情报输入",
      kind: "source",
      layer: -2,
      x: -240,
      y: 0,
      z: 25,
      radius: 8.5,
      url: previewNews.official_url || previewNews.url,
      meta: { quote: previewNews.translation?.summary_zh || previewNews.summary, subtitle: previewNews.source_name },
    });
    edges.push({ from: "src-single", to: "nexus" });
    ["一阶直接传导", "二阶链式扩散", "M4 可验证锚点"].forEach((lbl, i) => {
      const pid = `ghost-${i}`;
      nodes.push({
        id: pid,
        label: lbl,
        subtitle: "推演后生成",
        kind: "history",
        layer: 1,
        x: 195,
        y: (i - 1) * 76,
        z: i % 2 === 0 ? 40 : -40,
        radius: 5.5,
      });
      edges.push({ from: "nexus", to: pid, dashed: true });
    });
  }

  return { nodes, edges };
}

export default function PredictStudio() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const paramEventId = searchParams.get("eventId");
  const paramDossierId = searchParams.get("dossierId");
  const paramNewsId = searchParams.get("newsId");

  // Selector catalog state (so user can pick ANY news / event / dossier directly inside Prediction Studio!)
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerTab, setPickerTab] = useState<PickerTab>("analyzed");
  const [pickerQuery, setPickerQuery] = useState("");
  const [catalogNews, setCatalogNews] = useState<NewsOut[]>([]);
  const [catalogDossiers, setCatalogDossiers] = useState<DossierListItem[]>([]);

  // Active workspace data
  const [event, setEvent] = useState<EventOut | null>(null);
  const [analysis, setAnalysis] = useState<AnalysisResponse | null>(null);
  const [graph, setGraph] = useState<ImpactGraph | null>(null);
  const [forecasts, setForecasts] = useState<ForecastSummary[]>([]);
  const [previewDossier, setPreviewDossier] = useState<DossierListItem | null>(null);
  const [previewNews, setPreviewNews] = useState<NewsOut | null>(null);

  const [selectedNodeId, setSelectedNodeId] = useState<string>("nexus");
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const [whatIfEnabled, setWhatIfEnabled] = useState(false);
  const [resetSignal, setResetSignal] = useState(0);

  const [loading, setLoading] = useState(true);
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Node expansion form state
  const [focusQuestion, setFocusQuestion] = useState("");

  // Load picker catalog once
  useEffect(() => {
    const controller = new AbortController();
    Promise.allSettled([
      api.news({ data_mode: "live", scope: "all", signal: "high", dedup: true, limit: 80, offset: 0 }, controller.signal),
      v2Api.dossiers({ min_sources: 2, limit: 30 }, controller.signal),
    ]).then(([nRes, dRes]) => {
      if (nRes.status === "fulfilled") setCatalogNews(nRes.value.items);
      if (dRes.status === "fulfilled") setCatalogDossiers(dRes.value.items);
    });
    return () => controller.abort();
  }, []);

  const loadEventBundle = useCallback(async (eventId: string, signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    setPreviewDossier(null);
    setPreviewNews(null);
    setWhatIfEnabled(false);
    try {
      const [ev, an, gr, fcs] = await Promise.all([
        api.event(eventId, signal),
        api.analysis(eventId, signal),
        api.impacts(eventId, signal),
        forecastApi.list(eventId, signal).catch(() => [] as ForecastSummary[]),
      ]);
      setEvent(ev);
      setAnalysis(an);
      setGraph(gr);
      setForecasts(fcs);
      setSelectedNodeId("nexus");
    } catch (err) {
      if (!signal?.aborted) setError(errorMessage(err));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);

  // Resolve initial target from URL params or default to latest analyzed real event
  useEffect(() => {
    const controller = new AbortController();
    async function init() {
      if (paramEventId) {
        await loadEventBundle(paramEventId, controller.signal);
        return;
      }
      if (paramDossierId) {
        setLoading(true);
        setError(null);
        try {
          const list = await v2Api.dossiers({ min_sources: 1, limit: 60 }, controller.signal);
          const found = list.items.find((d) => d.id === paramDossierId) || null;
          if (found?.latest_analysis_event_id) {
            await loadEventBundle(found.latest_analysis_event_id, controller.signal);
            return;
          }
          setEvent(null);
          setAnalysis(null);
          setGraph(null);
          setForecasts([]);
          setPreviewNews(null);
          setPreviewDossier(found);
          setSelectedNodeId("nexus");
        } catch (err) {
          if (!controller.signal.aborted) setError(errorMessage(err));
        } finally {
          if (!controller.signal.aborted) setLoading(false);
        }
        return;
      }
      if (paramNewsId) {
        setLoading(true);
        setError(null);
        try {
          const item = await api.news({ data_mode: "all", scope: "all", limit: 100, offset: 0 }, controller.signal);
          const found = item.items.find((n) => n.id === paramNewsId) || null;
          if (found?.event_id) {
            await loadEventBundle(found.event_id, controller.signal);
            return;
          }
          setEvent(null);
          setAnalysis(null);
          setGraph(null);
          setForecasts([]);
          setPreviewDossier(null);
          setPreviewNews(found);
          setSelectedNodeId("nexus");
        } catch (err) {
          if (!controller.signal.aborted) setError(errorMessage(err));
        } finally {
          if (!controller.signal.aborted) setLoading(false);
        }
        return;
      }

      // Default: pick the latest analyzed multi-source dossier or latest analyzed live news!
      setLoading(true);
      try {
        const [dList, nList] = await Promise.all([
          v2Api.dossiers({ min_sources: 2, has_analysis: true, limit: 5 }, controller.signal),
          api.news({ data_mode: "live", scope: "all", signal: "high", limit: 40, offset: 0 }, controller.signal),
        ]);
        const defaultEventId =
          dList.items.find((d) => d.latest_analysis_event_id)?.latest_analysis_event_id ||
          nList.items.find((n) => n.event_id)?.event_id ||
          null;
        if (defaultEventId) {
          await loadEventBundle(defaultEventId, controller.signal);
        } else {
          setPreviewNews(nList.items[0] || null);
          setLoading(false);
        }
      } catch (err) {
        if (!controller.signal.aborted) {
          setError(errorMessage(err));
          setLoading(false);
        }
      }
    }
    init();
    return () => controller.abort();
  }, [paramEventId, paramDossierId, paramNewsId, loadEventBundle]);

  const { nodes, edges } = useMemo(
    () => buildLensGraph(event, analysis, graph, forecasts, previewDossier, previewNews),
    [event, analysis, graph, forecasts, previewDossier, previewNews],
  );

  // What-if simulation: dim negative/assumption branches & their descendants to visually test counterfactual!
  const removedImpactIds = useMemo(() => {
    if (!whatIfEnabled || !graph) return new Set<string>();
    const removed = new Set<string>();
    for (const imp of graph.impacts) {
      if (imp.kind === "assumption" || imp.direction === "negative") {
        removed.add(imp.id);
      }
    }
    // Cascade to children of removed nodes
    let changed = true;
    while (changed) {
      changed = false;
      for (const imp of graph.impacts) {
        if (!removed.has(imp.id) && imp.parent_ids.some((pid) => removed.has(pid))) {
          removed.add(imp.id);
          changed = true;
        }
      }
    }
    return removed;
  }, [whatIfEnabled, graph]);

  const selectedNode = useMemo(
    () => nodes.find((n) => n.id === selectedNodeId) || nodes.find((n) => n.id === "nexus") || null,
    [nodes, selectedNodeId],
  );

  const selectedImpact = useMemo(() => {
    if (!selectedNode?.impactId || !graph) return null;
    return graph.impacts.find((i) => i.id === selectedNode.impactId) || null;
  }, [selectedNode, graph]);

  const selectedForecast = useMemo(() => {
    if (!selectedNode?.forecastId) return null;
    return forecasts.find((f) => f.id === selectedNode.forecastId) || null;
  }, [selectedNode, forecasts]);

  // Actions
  const handleAnalyzeSingleNews = async () => {
    if (!previewNews) return;
    setActionBusy("analyze");
    setError(null);
    setStatusMessage("正在回溯历史脉络并调用模型生成五步因果与 3D 未来支线…");
    try {
      const ev = await api.analyze(previewNews.id);
      setStatusMessage("推演完成，3D 未来支线已生成。");
      router.replace(`/predict?eventId=${encodeURIComponent(ev.id)}`);
      await loadEventBundle(ev.id);
    } catch (err) {
      setError(errorMessage(err));
      setStatusMessage(null);
    } finally {
      setActionBusy(null);
    }
  };

  const handleDeepAnalyzeDossier = async () => {
    if (!previewDossier) return;
    setActionBusy("dossier");
    setError(null);
    setStatusMessage("正在自动抓录一手官方原文，并执行多源卷宗深度因果分析…");
    try {
      const res = await v2Api.deepAnalyzeDossier(previewDossier.id, true);
      setStatusMessage(`多源深度推演完成（融合 ${res.source_count} 源 · ${res.captured_pages} 篇一手原文 · ${res.prior_events_count} 条历史脉络）。`);
      router.replace(`/predict?eventId=${encodeURIComponent(res.event_id)}`);
      await loadEventBundle(res.event_id);
    } catch (err) {
      setError(errorMessage(err));
      setStatusMessage(null);
    } finally {
      setActionBusy(null);
    }
  };

  const handleExpandImpact = async (impactId: string) => {
    if (!event) return;
    setActionBusy("expand");
    setError(null);
    setStatusMessage("正在向下一层深挖连锁传导支线小球…");
    try {
      const res = await v2Api.expandImpact(event.id, impactId, {
        focus_question: focusQuestion.trim() || undefined,
        max_children: 2,
      });
      setGraph(res.graph);
      setFocusQuestion("");
      if (res.created.length > 0) {
        setSelectedNodeId(`imp-${res.created[0].impact_id}`);
        setStatusMessage(`已新增长出 ${res.created_count} 颗二阶未来支线小球。`);
      } else {
        setStatusMessage("当前方向未产生新的去重支线，可换一个追问焦点继续深挖。");
      }
    } catch (err) {
      setError(errorMessage(err));
      setStatusMessage(null);
    } finally {
      setActionBusy(null);
    }
  };

  const handleSuggestForecasts = async () => {
    if (!event) return;
    setActionBusy("suggest");
    setError(null);
    setStatusMessage("正在将可验证命题转化为结构化 M4 预测信标草案…");
    try {
      const res = await v2Api.suggestForecastDrafts(event.id, { max_suggestions: 2, save_as_drafts: true });
      const latest = await forecastApi.list(event.id);
      setForecasts(latest);
      setStatusMessage(`已生成并落盘 ${res.saved_count} 个 M4 预测信标草案（已挂接至 3D 支线末端，仍需人工 M2 审核发布）。`);
    } catch (err) {
      setError(errorMessage(err));
      setStatusMessage(null);
    } finally {
      setActionBusy(null);
    }
  };

  const filteredPickerItems = useMemo(() => {
    const q = pickerQuery.trim().toLowerCase();
    if (pickerTab === "dossiers") {
      return catalogDossiers.filter((d) => !q || d.title.toLowerCase().includes(q));
    }
    const base = pickerTab === "analyzed" ? catalogNews.filter((n) => Boolean(n.event_id)) : catalogNews;
    return base.filter(
      (n) =>
        !q ||
        n.title.toLowerCase().includes(q) ||
        (n.translation?.title_zh || "").toLowerCase().includes(q) ||
        n.source_name.toLowerCase().includes(q),
    );
  }, [pickerTab, pickerQuery, catalogNews, catalogDossiers]);

  const currentHeading =
    event?.title || previewDossier?.title || previewNews?.translation?.title_zh || previewNews?.title || "选择一条新闻或卷宗开始 3D 推演";

  return (
    <div className="h-[calc(100vh-52px)] md:h-screen flex flex-col px-4 sm:px-6 py-4 gap-3 overflow-hidden">
      {/* Top Studio Bar: Built-in News/Dossier Switcher + 3D Action Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 shrink-0">
        {/* Built-in Event / News Selector Button */}
        <div className="relative min-w-0 flex-1 max-w-xl">
          <button
            type="button"
            onClick={() => setPickerOpen((v) => !v)}
            className="w-full flex items-center justify-between gap-3 px-3.5 py-2 rounded-xl border text-left transition hover:border-white/25"
            style={{ background: "var(--bg-surface)", borderColor: pickerOpen ? "var(--border-strong)" : "var(--border-default)" }}
          >
            <div className="min-w-0 flex items-center gap-2.5">
              <span
                className="px-2 py-0.5 rounded text-[11px] shrink-0"
                style={{ background: "rgba(240,242,246,0.10)", color: "var(--text-bright)" }}
              >
                {event ? "3D 已推演" : previewDossier ? "多源卷宗" : "选新闻"}
              </span>
              <span className="text-xs sm:text-[13.5px] font-medium truncate" style={{ color: "var(--text-bright)" }}>
                {currentHeading}
              </span>
            </div>
            <span className="text-xs shrink-0" style={{ color: "var(--text-secondary)" }}>
              切换新闻 ▾
            </span>
          </button>

          {/* Command Picker Popover */}
          {pickerOpen && (
            <div
              className="absolute left-0 right-0 mt-2 rounded-2xl border shadow-2xl z-40 overflow-hidden"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-strong)" }}
            >
              <div className="p-3 border-b space-y-2.5" style={{ borderColor: "var(--border-subtle)" }}>
                <input
                  type="search"
                  autoFocus
                  value={pickerQuery}
                  onChange={(e) => setPickerQuery(e.target.value)}
                  placeholder="搜索已推演事件、多源卷宗或任意新闻…"
                  className="w-full px-3 py-1.5 text-xs"
                />
                <div className="flex items-center gap-1.5 text-xs">
                  {(
                    [
                      ["analyzed", "已建 3D 支线"],
                      ["dossiers", "多源卷宗"],
                      ["all_news", "全部新闻（点选即推演）"],
                    ] as Array<[PickerTab, string]>
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      onClick={() => setPickerTab(id)}
                      className="px-2.5 py-1 rounded-lg border transition"
                      style={{
                        background: pickerTab === id ? "rgba(240,242,246,0.12)" : "transparent",
                        borderColor: pickerTab === id ? "rgba(240,242,246,0.25)" : "transparent",
                        color: pickerTab === id ? "var(--text-bright)" : "var(--text-secondary)",
                      }}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="max-h-72 overflow-y-auto divide-y" style={{ borderColor: "var(--border-subtle)" }}>
                {pickerTab === "dossiers" ? (
                  (filteredPickerItems as DossierListItem[]).map((d) => (
                    <button
                      key={d.id}
                      type="button"
                      onClick={() => {
                        setPickerOpen(false);
                        router.push(
                          d.latest_analysis_event_id
                            ? `/predict?eventId=${encodeURIComponent(d.latest_analysis_event_id)}`
                            : `/predict?dossierId=${encodeURIComponent(d.id)}`,
                        );
                      }}
                      className="w-full text-left px-3.5 py-2.5 hover:bg-white/5 transition flex items-center justify-between gap-3"
                    >
                      <span className="text-xs truncate" style={{ color: "var(--text-primary)" }}>{d.title}</span>
                      <span className="text-[11px] shrink-0 technical" style={{ color: "var(--text-dim)" }}>
                        {d.source_count} 源 · {d.has_analysis ? "已推演" : "待推演"}
                      </span>
                    </button>
                  ))
                ) : (
                  (filteredPickerItems as NewsOut[]).map((n) => (
                    <button
                      key={n.id}
                      type="button"
                      onClick={() => {
                        setPickerOpen(false);
                        router.push(
                          n.event_id
                            ? `/predict?eventId=${encodeURIComponent(n.event_id)}`
                            : `/predict?newsId=${encodeURIComponent(n.id)}`,
                        );
                      }}
                      className="w-full text-left px-3.5 py-2.5 hover:bg-white/5 transition flex items-center justify-between gap-3"
                    >
                      <div className="min-w-0">
                        <div className="text-xs truncate" style={{ color: "var(--text-primary)" }}>
                          {n.translation?.title_zh || n.title}
                        </div>
                        <div className="text-[11px] mt-0.5" style={{ color: "var(--text-dim)" }}>
                          {n.source_name}
                        </div>
                      </div>
                      <span
                        className="text-[11px] px-2 py-0.5 rounded-full shrink-0"
                        style={{
                          background: n.event_id ? "var(--tone-pos-bg)" : "rgba(255,255,255,0.05)",
                          color: n.event_id ? "var(--tone-pos)" : "var(--text-dim)",
                        }}
                      >
                        {n.event_id ? "查看支线" : "去推演"}
                      </span>
                    </button>
                  ))
                )}
                {filteredPickerItems.length === 0 && (
                  <div className="p-6 text-center text-xs" style={{ color: "var(--text-dim)" }}>
                    没有匹配的记录
                  </div>
                )}
              </div>
            </div>
          )}
        </div>

        {/* Right Controls */}
        <div className="flex flex-wrap items-center gap-2">
          {event && (
            <>
              <button
                type="button"
                onClick={() => setWhatIfEnabled((v) => !v)}
                className="px-3 py-1.5 rounded-lg text-xs border transition"
                style={{
                  background: whatIfEnabled ? "var(--tone-neg-bg)" : "var(--bg-surface)",
                  borderColor: whatIfEnabled ? "rgba(201,155,142,0.4)" : "var(--border-subtle)",
                  color: whatIfEnabled ? "var(--tone-neg)" : "var(--text-primary)",
                }}
              >
                {whatIfEnabled ? "假设剪枝: 承压支线已虚化" : "假设反转推演"}
              </button>
              <button
                type="button"
                disabled={actionBusy !== null}
                onClick={handleSuggestForecasts}
                className="px-3 py-1.5 rounded-lg text-xs border transition hover:border-white/30"
                style={{ background: "var(--tone-beacon-bg)", borderColor: "rgba(217,199,158,0.32)", color: "var(--tone-beacon)" }}
              >
                {actionBusy === "suggest" ? "生成中…" : "+ 生成 M4 预测信标"}
              </button>
            </>
          )}
          {previewDossier && !event && (
            <button
              type="button"
              disabled={actionBusy !== null}
              onClick={handleDeepAnalyzeDossier}
              className="px-3.5 py-1.5 rounded-lg text-xs font-medium transition"
              style={{ background: "var(--text-bright)", color: "#111214" }}
            >
              {actionBusy === "dossier" ? "抓录并推演中…" : "✦ 抓录一手原文 + 多源 3D 推演"}
            </button>
          )}
          {previewNews && !event && (
            <button
              type="button"
              disabled={actionBusy !== null}
              onClick={handleAnalyzeSingleNews}
              className="px-3.5 py-1.5 rounded-lg text-xs font-medium transition"
              style={{ background: "var(--text-bright)", color: "#111214" }}
            >
              {actionBusy === "analyze" ? "模型推演中…" : "✦ 启动 3D 因果推演"}
            </button>
          )}
          <button
            type="button"
            onClick={() => setResetSignal((n) => n + 1)}
            className="px-2.5 py-1.5 rounded-lg text-xs border"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}
          >
            重置视角
          </button>
          <button
            type="button"
            onClick={() => setInspectorOpen((v) => !v)}
            className="px-2.5 py-1.5 rounded-lg text-xs border"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}
          >
            {inspectorOpen ? "收起检视" : "展开检视"}
          </button>
        </div>
      </div>

      {statusMessage && (
        <div
          className="px-3.5 py-2 rounded-xl border text-xs shrink-0 flex items-center justify-between"
          style={{ background: "var(--bg-surface)", borderColor: "var(--border-default)", color: "var(--text-bright)" }}
        >
          <span>{statusMessage}</span>
          <button type="button" onClick={() => setStatusMessage(null)} className="opacity-60 hover:opacity-100">✕</button>
        </div>
      )}
      {error && <div className="error-banner shrink-0">{error}</div>}

      {/* Main Split Stage: Full-Bleed 3D Canvas + Collapsible Matte-Glass Inspector */}
      <div className="flex-1 min-h-0 flex flex-col lg:flex-row gap-3">
        <div className="flex-1 min-w-0 min-h-[380px] relative">
          {loading ? (
            <div
              className="w-full h-full rounded-2xl border flex items-center justify-center text-xs"
              style={{ background: "#0e0f12", borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}
            >
              正在构建 3D 因果透镜空间…
            </div>
          ) : (
            <Lens3DCanvas
              nodes={nodes}
              edges={edges}
              selectedId={selectedNodeId}
              onSelect={(id) => {
                setSelectedNodeId(id);
                setInspectorOpen(true);
              }}
              removedImpactIds={removedImpactIds}
              emptyMessage="请点击左上角「切换新闻 ▾」选择任意新闻或多源卷宗开启 3D 未来推演"
              resetSignal={resetSignal}
            />
          )}
        </div>

        {/* Right Matte-Glass Inspector */}
        {inspectorOpen && (
          <aside
            aria-label="节点深度推理检视面板"
            className="w-full lg:w-[370px] shrink-0 rounded-2xl border p-4 overflow-y-auto space-y-4"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            {!selectedNode ? (
              <div className="text-xs py-8 text-center" style={{ color: "var(--text-dim)" }}>
                点击 3D 画布上的任意小球查看推理逻辑
              </div>
            ) : selectedNode.kind === "nexus" && event && analysis ? (
              /* CORE NEXUS INSPECTOR: 5-Step Underlying Causal Framework */
              <div className="space-y-4">
                <div>
                  <div className="text-[11px] uppercase tracking-wider" style={{ color: "var(--text-dim)" }}>
                    ◎ 核心事件透镜 · {event.model_name || "已存推演"}
                  </div>
                  <h2 className="text-[15px] font-semibold mt-1 leading-snug" style={{ color: "var(--text-bright)" }}>
                    {event.title}
                  </h2>
                  <p className="text-xs mt-2 leading-relaxed" style={{ color: "var(--text-primary)" }}>
                    {event.summary}
                  </p>
                </div>

                {/* Step 1: Background */}
                {(analysis.analysis.background?.length || 0) > 0 && (
                  <div className="space-y-1.5 pt-3 border-t" style={{ borderColor: "var(--border-subtle)" }}>
                    <div className="text-xs font-medium" style={{ color: "var(--text-bright)" }}>1. 历史与主体背景</div>
                    {analysis.analysis.background!.map((b, i) => (
                      <p key={i} className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                        • {b.description}
                      </p>
                    ))}
                  </div>
                )}

                {/* Step 2: Strategic Motive */}
                {(analysis.analysis.significance?.length || 0) > 0 && (
                  <div className="space-y-1.5 pt-3 border-t" style={{ borderColor: "var(--border-subtle)" }}>
                    <div className="text-xs font-medium" style={{ color: "var(--text-bright)" }}>2. 为什么此时做这件事（底层动机）</div>
                    {analysis.analysis.significance!.map((s, i) => (
                      <p key={i} className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                        • {s.description}
                      </p>
                    ))}
                  </div>
                )}

                {/* Step 3: Concrete Changes */}
                <div className="space-y-1.5 pt-3 border-t" style={{ borderColor: "var(--border-subtle)" }}>
                  <div className="text-xs font-medium" style={{ color: "var(--text-bright)" }}>3. 本次具体可检验变化</div>
                  {analysis.analysis.changes.map((c, i) => (
                    <p key={i} className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                      • {c.description}
                    </p>
                  ))}
                </div>

                {/* Step 5: Verification Questions */}
                {(analysis.analysis.verification_questions?.length || 0) > 0 && (
                  <div className="space-y-1.5 pt-3 border-t" style={{ borderColor: "var(--border-subtle)" }}>
                    <div className="text-xs font-medium" style={{ color: "var(--tone-beacon)" }}>4. 后续可验证观察命题</div>
                    {analysis.analysis.verification_questions!.map((q, i) => (
                      <p key={i} className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                        {i + 1}. {q}
                      </p>
                    ))}
                  </div>
                )}

                <div className="pt-3 border-t flex flex-wrap gap-2 text-xs" style={{ borderColor: "var(--border-subtle)" }}>
                  <Link
                    href={`/events/${event.id}/scenarios`}
                    className="px-2.5 py-1 rounded-lg border hover:border-white/25"
                    style={{ borderColor: "var(--border-default)", color: "var(--text-primary)" }}
                  >
                    M3 情景推演详情
                  </Link>
                  <Link
                    href={`/events/${event.id}/forecasts`}
                    className="px-2.5 py-1 rounded-lg border hover:border-white/25"
                    style={{ borderColor: "var(--border-default)", color: "var(--text-primary)" }}
                  >
                    M4 预测管理
                  </Link>
                </div>
              </div>
            ) : selectedImpact ? (
              /* FUTURE BRANCH SPHERE INSPECTOR + LIVE B1 NODE EXPANSION */
              <div className="space-y-4">
                <div>
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="uppercase tracking-wider" style={{ color: "var(--text-dim)" }}>
                      {selectedImpact.level === "direct" ? "一阶未来支线" : "二阶深挖支线"}
                    </span>
                    <span
                      className="px-2 py-0.5 rounded-full"
                      style={{
                        background:
                          selectedImpact.direction === "positive"
                            ? "var(--tone-pos-bg)"
                            : selectedImpact.direction === "negative"
                              ? "var(--tone-neg-bg)"
                              : "rgba(255,255,255,0.06)",
                        color:
                          selectedImpact.direction === "positive"
                            ? "var(--tone-pos)"
                            : selectedImpact.direction === "negative"
                              ? "var(--tone-neg)"
                              : "var(--text-primary)",
                      }}
                    >
                      {selectedImpact.direction === "positive"
                        ? "正向受益"
                        : selectedImpact.direction === "negative"
                          ? "承压风险"
                          : "双向博弈"}
                    </span>
                  </div>
                  <h2 className="text-[15px] font-semibold mt-1" style={{ color: "var(--text-bright)" }}>
                    {selectedImpact.target}
                  </h2>
                  <p className="text-xs mt-1.5 leading-relaxed" style={{ color: "var(--text-primary)" }}>
                    {selectedImpact.description}
                  </p>
                </div>

                {/* Causal Reasoning Formula */}
                <div
                  className="p-3 rounded-xl border space-y-1"
                  style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
                >
                  <div className="text-[11px] font-medium" style={{ color: "var(--text-bright)" }}>
                    底层传导机制（为什么这样推）
                  </div>
                  <p className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                    {selectedImpact.reasoning || "基于事件变化与主体约束的传导推断。"}
                  </p>
                </div>

                {/* Falsification Conditions */}
                {selectedImpact.uncertainties.length > 0 && (
                  <div className="space-y-1.5">
                    <div className="text-xs font-medium" style={{ color: "var(--text-bright)" }}>
                      证伪与反转条件
                    </div>
                    {selectedImpact.uncertainties.map((u, i) => (
                      <p key={i} className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                        • {u}
                      </p>
                    ))}
                  </div>
                )}

                {/* B1 Live Deep Expansion Box */}
                <div
                  className="p-3 rounded-xl border space-y-2.5"
                  style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-default)" }}
                >
                  <div className="text-xs font-medium" style={{ color: "var(--text-bright)" }}>
                    ✦ 向下一层深挖新支线小球
                  </div>
                  <textarea
                    rows={2}
                    value={focusQuestion}
                    onChange={(e) => setFocusQuestion(e.target.value)}
                    placeholder="可选追问焦点：如“会如何传导到上游硬件供应商或监管预算？”"
                    className="w-full px-2.5 py-1.5 text-xs resize-none"
                  />
                  <button
                    type="button"
                    disabled={actionBusy !== null}
                    onClick={() => handleExpandImpact(selectedImpact.id)}
                    className="w-full py-2 rounded-lg text-xs font-medium transition"
                    style={{ background: "var(--text-bright)", color: "#111214" }}
                  >
                    {actionBusy === "expand" ? "正在推演二阶支线…" : "+ 深挖 2 颗二阶未来小球"}
                  </button>
                </div>
              </div>
            ) : selectedForecast ? (
              /* FORECAST BEACON INSPECTOR */
              <div className="space-y-3">
                <div className="text-[11px] uppercase tracking-wider" style={{ color: "var(--tone-beacon)" }}>
                  ◎ M4 可验证预测信标 · {selectedForecast.status}
                </div>
                <h2 className="text-sm font-semibold leading-snug" style={{ color: "var(--text-bright)" }}>
                  {selectedForecast.definition.rule.metric}
                </h2>
                <p className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                  {selectedForecast.definition.question}
                </p>
                <div
                  className="p-3 rounded-xl border space-y-1.5 text-xs technical"
                  style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
                >
                  <div>核验来源：{selectedForecast.definition.source_name}</div>
                  <div>触发阈值：≥ {selectedForecast.definition.rule.threshold} {selectedForecast.definition.rule.unit}</div>
                  <div>观察窗口：{selectedForecast.definition.rule.window_days} 天</div>
                </div>
                <Link
                  href="/forecasts"
                  className="block text-center py-2 rounded-lg text-xs font-medium border hover:border-white/30"
                  style={{ borderColor: "var(--border-default)", color: "var(--text-bright)" }}
                >
                  前往预测核验账本 →
                </Link>
              </div>
            ) : selectedNode.kind === "history" && selectedNode.eventId ? (
              /* PRIOR HISTORICAL EVENT SPHERE INSPECTOR */
              <div className="space-y-3">
                <div className="text-[11px] uppercase tracking-wider" style={{ color: "var(--text-dim)" }}>
                  ◷ 历史前序脉络球 · {String(selectedNode.meta?.date || "")}
                </div>
                <h2 className="text-sm font-semibold" style={{ color: "var(--text-bright)" }}>
                  {selectedNode.label}
                </h2>
                <p className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                  {String(selectedNode.meta?.summary || "")}
                </p>
                <button
                  type="button"
                  onClick={() => router.push(`/predict?eventId=${encodeURIComponent(selectedNode.eventId!)}`)}
                  className="w-full py-2 rounded-lg text-xs font-medium border hover:border-white/30"
                  style={{ borderColor: "var(--border-default)", color: "var(--text-bright)" }}
                >
                  切换到此历史事件的 3D 沙盘 →
                </button>
              </div>
            ) : (
              /* SOURCE OR PREVIEW SPHERE INSPECTOR */
              <div className="space-y-3">
                <div className="text-[11px] uppercase tracking-wider" style={{ color: "var(--text-dim)" }}>
                  {selectedNode.subtitle || "情报输入球"}
                </div>
                <h2 className="text-sm font-semibold" style={{ color: "var(--text-bright)" }}>
                  {selectedNode.label}
                </h2>
                {Boolean(selectedNode.meta?.quote) && (
                  <blockquote
                    className="p-3 rounded-xl border text-xs leading-relaxed"
                    style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}
                  >
                    “{String(selectedNode.meta?.quote)}”
                  </blockquote>
                )}
                {selectedNode.url && safeUrl(selectedNode.url) && (
                  <a
                    href={safeUrl(selectedNode.url)!}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-block text-xs underline opacity-80 hover:opacity-100"
                    style={{ color: "var(--text-primary)" }}
                  >
                    打开原始出处 ↗
                  </a>
                )}
              </div>
            )}
          </aside>
        )}
      </div>
    </div>
  );
}
