"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, errorMessage } from "@/lib/api";
import { exportDirectionCardPng } from "@/lib/export-card";
import { forecastApi } from "@/lib/forecast-api";
import { safeUrl } from "@/lib/format";
import type { AnalysisResponse, EventOut, ImpactGraph, NewsOut } from "@/lib/types";
import type { ForecastSummary } from "@/lib/forecast-api";
import { v2Api, type DossierListItem, type MarketQuote } from "@/lib/v2-api";
import Lens3DCanvas, { type LensEdge, type LensNode } from "./lens-3d-canvas";

type PickerTab = "analyzed" | "dossiers" | "all_news";

function computeBranchProbability(
  depthLayer: number,
  parentProb: number | null,
  kind: string,
  direction: string,
  uncertaintiesCount: number,
  sourceCount: number,
  calibrationMultiplier = 1.0,
  calibrationSamples = 0,
): { prob: number; condPct: number; formula: string } {
  let baseCond = depthLayer <= 1 ? 72 : depthLayer === 2 ? 64 : 56;
  if (kind === "assumption") baseCond -= 14;
  else if (kind === "official_statement" || kind === "fact") baseCond += 5;
  if (direction === "mixed" || direction === "unknown") baseCond -= 6;
  if (sourceCount >= 3) baseCond += 5;
  else if (sourceCount === 2) baseCond += 3;
  baseCond -= Math.min(12, Math.max(0, uncertaintiesCount - 1) * 4);
  const mult = Math.max(0.78, Math.min(1.15, calibrationMultiplier || 1.0));
  const condPct = Math.max(35, Math.min(86, Math.round(baseCond * mult)));
  const calNote =
    calibrationSamples >= 5 && Math.abs(mult - 1.0) >= 0.01
      ? `，已按近 ${calibrationSamples} 次真实检验平滑校准 ×${mult.toFixed(2)}`
      : "";

  if (depthLayer <= 1 || parentProb === null) {
    const prob = Math.max(38, Math.min(86, condPct));
    return {
      prob,
      condPct,
      formula: `直接传导概率约 ${prob}%（结合信源印证与 ${Math.max(1, uncertaintiesCount)} 项不确定条件${calNote}，上限不超过 86%，绝非 100%）`,
    };
  }
  const raw = Math.round(parentProb * (condPct / 100));
  const prob = Math.max(8, Math.min(parentProb - 6, raw));
  return {
    prob,
    condPct,
    formula: `综合概率约 ${prob}%（上层 ${parentProb}% × 本步传导约 ${condPct}%${calNote}，链条越往后不确定性逐级递减）`,
  };
}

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
  calMult = 1.0,
  calSamples = 0,
): { nodes: LensNode[]; edges: LensEdge[] } {
  const nodes: LensNode[] = [];
  const edges: LensEdge[] = [];

  // Mode A: Analyzed Event -> full 3D convergence-to-branching topology!
  if (event && graph) {
    // 1. Center Nexus Sphere
    nodes.push({
      id: "nexus",
      label: event.title,
      subtitle: "核心事件",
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
    const impactProb = new Map<string, number>();
    const totalSources = Math.max(1, sourceItems.length);

    sortedDirect.forEach((imp, i) => {
      const kind =
        imp.direction === "positive" ? "branch_pos" : imp.direction === "negative" ? "branch_neg" : "branch_mix";
      const pos = { x: 162, y: directYs[i], z: i % 2 === 0 ? 48 : -44 };
      const { prob, formula } = computeBranchProbability(
        1,
        null,
        imp.kind,
        imp.direction,
        imp.uncertainties?.length || 1,
        totalSources,
        calMult,
        calSamples,
      );
      impactPos.set(imp.id, pos);
      impactProb.set(imp.id, prob);
      const nid = `imp-${imp.id}`;
      nodes.push({
        id: nid,
        label: imp.target,
        subtitle: `${imp.direction === "positive" ? "直接利好" : imp.direction === "negative" ? "直接承压" : "直接影响"} · 概率 ${prob}%`,
        kind,
        layer: 1,
        ...pos,
        radius: 9.5,
        impactId: imp.id,
        probabilityPct: prob,
        probFormula: formula,
        meta: { impact: imp },
      });
      edges.push({ from: "nexus", to: nid });
    });

    // Place 2nd/3rd/4th-order indirect impacts via topological depth passes so deep chains never overlap or lose parent coords
    const remaining = [...indirect];
    const impactDepth = new Map<string, number>();
    for (const imp of sortedDirect) impactDepth.set(imp.id, 1);

    let passGuard = 0;
    while (remaining.length > 0 && passGuard < 8) {
      passGuard += 1;
      const ready: typeof indirect = [];
      const deferred: typeof indirect = [];
      for (const imp of remaining) {
        const knownParent = imp.parent_ids.find((pid) => impactPos.has(pid));
        if (knownParent || passGuard === 8) {
          ready.push(imp);
        } else {
          deferred.push(imp);
        }
      }
      remaining.length = 0;
      remaining.push(...deferred);

      // Group ready nodes by their resolved parent so siblings fan out evenly from their parent
      const byParent = new Map<string, typeof indirect>();
      for (const imp of ready) {
        const pid = imp.parent_ids.find((id) => impactPos.has(id)) || imp.parent_ids[0] || "orphan";
        if (!byParent.has(pid)) byParent.set(pid, []);
        byParent.get(pid)!.push(imp);
      }

      const placedYsByDepth = new Map<number, number[]>();
      for (const [parentId, children] of byParent.entries()) {
        const parentPos = impactPos.get(parentId) || { x: 162, y: 0, z: 0 };
        const parentDepth = impactDepth.get(parentId) || 1;
        const depth = parentDepth + 1;
        const usedYs = placedYsByDepth.get(depth) || [];
        const offsets = spreadPositions(children.length, Math.min(160, Math.max(66, children.length * 64)));

        children.forEach((imp, idx) => {
          let y = parentPos.y + offsets[idx];
          // Avoid vertical label collisions with other branches at the same depth
          let tries = 0;
          while (usedYs.some((uy) => Math.abs(uy - y) < 44) && tries < 10) {
            y += tries % 2 === 0 ? 48 : -48;
            tries += 1;
          }
          usedYs.push(y);
          placedYsByDepth.set(depth, usedYs);

          const kind =
            imp.direction === "positive" ? "branch_pos" : imp.direction === "negative" ? "branch_neg" : "branch_mix";
          const pos = {
            x: 162 + (depth - 1) * 168,
            y: Math.max(-340, Math.min(340, y)),
            z: parentPos.z * 0.65 + (idx % 2 === 0 ? 46 : -46),
          };
          const parentProb = impactProb.get(parentId) ?? 64;
          const { prob, formula } = computeBranchProbability(
            depth,
            parentProb,
            imp.kind,
            imp.direction,
            imp.uncertainties?.length || 1,
            totalSources,
            calMult,
            calSamples,
          );
          impactPos.set(imp.id, pos);
          impactDepth.set(imp.id, depth);
          impactProb.set(imp.id, prob);
          const nid = `imp-${imp.id}`;
          nodes.push({
            id: nid,
            label: imp.target,
            subtitle: `${depth === 2 ? "二层连锁" : `第 ${depth} 层延伸`} · 概率 ${prob}%`,
            kind,
            layer: depth,
            ...pos,
            radius: Math.max(6.2, 8.2 - (depth - 2) * 0.6),
            impactId: imp.id,
            probabilityPct: prob,
            probFormula: formula,
            meta: { impact: imp },
          });
          edges.push({ from: impactPos.has(parentId) ? `imp-${parentId}` : "nexus", to: nid });
        });
      }
    }

    // 5. Terminal Layer: Verifiable M4 Forecast Beacon spheres placed cleanly to the right of their parent branch
    forecasts.slice(0, 6).forEach((fc, idx) => {
      const parentPos = impactPos.get(fc.definition.impact_id) || { x: 240, y: (idx - 1) * 65, z: 20 };
      const parentDepth = impactDepth.get(fc.definition.impact_id) || 2;
      const fid = `fc-${fc.id}`;
      nodes.push({
        id: fid,
        label: fc.definition.rule.metric,
        subtitle: "后续观察看点",
        kind: "forecast",
        layer: parentDepth + 1,
        x: parentPos.x + 155,
        y: Math.max(-300, Math.min(300, parentPos.y + (idx % 2 === 0 ? -28 : 28))),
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
    ["可能的利好变化", "多方拉扯变化", "潜在风险压力"].forEach((lbl, i) => {
      const pid = `ghost-${i}`;
      nodes.push({
        id: pid,
        label: lbl,
        subtitle: "点上方生成走向",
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
    ["直接受影响方", "后续连锁反应", "未来观察看点"].forEach((lbl, i) => {
      const pid = `ghost-${i}`;
      nodes.push({
        id: pid,
        label: lbl,
        subtitle: "分析后自动长出",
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

  // In-studio Multi-News Cross-Domain Convergence Builder
  const [fusionOpen, setFusionOpen] = useState(false);
  const [fusionQuery, setFusionQuery] = useState("");
  const [fusionSelected, setFusionSelected] = useState<string[]>([]);
  const [fusionPrompt, setFusionPrompt] = useState("");

  // Active workspace data
  const [event, setEvent] = useState<EventOut | null>(null);
  const [analysis, setAnalysis] = useState<AnalysisResponse | null>(null);
  const [graph, setGraph] = useState<ImpactGraph | null>(null);
  const [forecasts, setForecasts] = useState<ForecastSummary[]>([]);
  const [marketAssets, setMarketAssets] = useState<MarketQuote[]>([]);
  const [calState, setCalState] = useState<{ mult: number; samples: number }>({ mult: 1.0, samples: 0 });
  const [previewDossier, setPreviewDossier] = useState<DossierListItem | null>(null);
  const [previewNews, setPreviewNews] = useState<NewsOut | null>(null);

  const [selectedNodeId, setSelectedNodeId] = useState<string>("nexus");
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const [whatIfEnabled, setWhatIfEnabled] = useState(false);
  const [resetSignal, setResetSignal] = useState(0);
  const [focusSignal, setFocusSignal] = useState(0);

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
      api.news({ data_mode: "live", scope: "all", signal: "high", dedup: true, exclude_aggregators: true, limit: 80, offset: 0 }, controller.signal),
      v2Api.dossiers({ min_sources: 2, limit: 30 }, controller.signal),
      v2Api.quantCalibration(true, controller.signal),
    ]).then(([nRes, dRes, cRes]) => {
      if (nRes.status === "fulfilled") setCatalogNews(nRes.value.items);
      if (dRes.status === "fulfilled") setCatalogDossiers(dRes.value.items);
      if (cRes.status === "fulfilled" && cRes.value.overall) {
        setCalState({
          mult: cRes.value.overall.multiplier || 1.0,
          samples: cRes.value.overall.sample_count || 0,
        });
      }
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
      // Fetch mapped global market quotes asynchronously (never blocks 3D canvas render)
      setMarketAssets([]);
      v2Api
        .eventMarketContext(eventId, signal)
        .then((res) => setMarketAssets(res.assets || []))
        .catch(() => {});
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
    () => buildLensGraph(event, analysis, graph, forecasts, previewDossier, previewNews, calState.mult, calState.samples),
    [event, analysis, graph, forecasts, previewDossier, previewNews, calState.mult, calState.samples],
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

  const handleStudioFusion = async () => {
    if (fusionSelected.length < 2) return;
    setActionBusy("fusion");
    setError(null);
    setStatusMessage(`正在把选中的 ${fusionSelected.length} 条跨领域新闻汇入 3D 透镜进行合流推演…`);
    try {
      const res = await v2Api.synthesizeMultiNews({
        news_ids: fusionSelected,
        focus_question: fusionPrompt.trim() || undefined,
      });
      setFusionOpen(false);
      setFusionSelected([]);
      setFusionPrompt("");
      setStatusMessage(`合流推演完成（汇入 ${res.source_count} 条动态）。`);
      router.replace(`/predict?eventId=${encodeURIComponent(res.event_id)}`);
      await loadEventBundle(res.event_id);
    } catch (err) {
      setError(errorMessage(err));
      setStatusMessage(null);
    } finally {
      setActionBusy(null);
    }
  };

  const fusionCandidates = useMemo(() => {
    const q = fusionQuery.trim().toLowerCase();
    return catalogNews
      .filter((n) => {
        if (!q) return true;
        return (
          n.title.toLowerCase().includes(q) ||
          (n.translation?.title_zh || "").toLowerCase().includes(q) ||
          n.source_name.toLowerCase().includes(q)
        );
      })
      .slice(0, 30);
  }, [catalogNews, fusionQuery]);

  // Actions
  const handleAnalyzeSingleNews = async () => {
    if (!previewNews) return;
    setActionBusy("analyze");
    setError(null);
    setStatusMessage("正在结合过往动态，帮你梳理这件事的后续走向…");
    try {
      const ev = await api.analyze(previewNews.id);
      setStatusMessage("分析完成，未来走向图已生成。");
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
    setStatusMessage("正在补充读取官网原文，并综合多方报道生成走向…");
    try {
      const res = await v2Api.deepAnalyzeDossier(previewDossier.id, true);
      setStatusMessage(`分析完成（综合了 ${res.source_count} 家报道与 ${res.prior_events_count} 条过往相关动态）。`);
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
    setStatusMessage("正在顺着这条线继续往后看…");
    try {
      const res = await v2Api.expandImpact(event.id, impactId, {
        focus_question: focusQuestion.trim() || undefined,
        max_children: 2,
      });
      setGraph(res.graph);
      setFocusQuestion("");
      if (res.created.length > 0) {
        setSelectedNodeId(`imp-${res.created[0].impact_id}`);
        setFocusSignal((n) => n + 1);
        setStatusMessage(`已沿着这条线展开 ${res.created_count} 个新的后续变化，镜头已自动移到新支线。`);
      } else {
        setStatusMessage("这个角度暂时没有新的延伸，可以换个关心的问题再试。");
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
    setStatusMessage("正在帮你挑出后面最值得盯紧的几个看点…");
    try {
      const res = await v2Api.suggestForecastDrafts(event.id, { max_suggestions: 2, save_as_drafts: true });
      const latest = await forecastApi.list(event.id);
      setForecasts(latest);
      setStatusMessage(`已记下 ${res.saved_count} 条后续看点，直接挂在画布最右侧。`);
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
                {event ? "当前事件" : previewDossier ? "多方报道" : "选消息"}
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
                  placeholder="搜一条新闻或热议事件…"
                  className="w-full px-3 py-1.5 text-xs"
                />
                <div className="flex items-center gap-1.5 text-xs">
                  {(
                    [
                      ["analyzed", "已有走向"],
                      ["dossiers", "多方热议"],
                      ["all_news", "全部新闻（点选即看）"],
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
        <div className="flex flex-wrap items-center gap-2 relative">
          <button
            type="button"
            onClick={() => {
              setPickerOpen(false);
              setFusionOpen((v) => !v);
            }}
            className="px-3 py-1.5 rounded-lg text-xs font-medium border transition hover:border-white/30"
            style={{
              background: fusionOpen ? "var(--tone-beacon-bg)" : "var(--bg-surface)",
              borderColor: fusionOpen ? "rgba(217,199,158,0.45)" : "var(--border-default)",
              color: fusionOpen ? "var(--tone-beacon)" : "var(--text-bright)",
            }}
          >
            ✦ 多事件合流 {fusionSelected.length > 0 ? `(${fusionSelected.length})` : ""}
          </button>

          {fusionOpen && (
            <div
              aria-label="画板内多事件合流推演"
              className="absolute right-0 top-10 w-[min(92vw,440px)] rounded-2xl border shadow-2xl z-40 p-4 space-y-3"
              style={{ background: "var(--bg-surface)", borderColor: "var(--border-strong)" }}
            >
              <div className="flex items-center justify-between">
                <div>
                  <div className="text-xs font-semibold" style={{ color: "var(--text-bright)" }}>
                    ✦ 跨领域多事件合流推演
                  </div>
                  <div className="text-[11px] mt-0.5" style={{ color: "var(--text-dim)" }}>
                    任选 2~4 条全球动态（如 AI + 宏观 + 能源），看它们交汇后的走向
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setFusionOpen(false)}
                  className="text-xs opacity-65 hover:opacity-100"
                  style={{ color: "var(--text-secondary)" }}
                >
                  ✕
                </button>
              </div>

              <input
                type="search"
                value={fusionQuery}
                onChange={(e) => setFusionQuery(e.target.value)}
                placeholder="搜任意全球新闻或来源…"
                className="w-full px-3 py-1.5 text-xs rounded-xl border"
                style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-bright)" }}
              />

              <div className="max-h-56 overflow-y-auto divide-y rounded-xl border" style={{ borderColor: "var(--border-subtle)" }}>
                {fusionCandidates.map((n) => {
                  const checked = fusionSelected.includes(n.id);
                  return (
                    <button
                      key={n.id}
                      type="button"
                      onClick={() =>
                        setFusionSelected((prev) =>
                          prev.includes(n.id)
                            ? prev.filter((id) => id !== n.id)
                            : prev.length < 4
                              ? [...prev, n.id]
                              : prev,
                        )
                      }
                      className="w-full text-left px-3 py-2 text-xs flex items-start gap-2.5 transition hover:bg-white/5"
                      style={{ background: checked ? "rgba(217,199,158,0.08)" : "transparent" }}
                    >
                      <span
                        className="mt-0.5 w-4 h-4 rounded border flex items-center justify-center text-[10px] shrink-0"
                        style={{
                          borderColor: checked ? "var(--tone-beacon)" : "var(--border-default)",
                          color: "var(--tone-beacon)",
                        }}
                      >
                        {checked ? "✓" : ""}
                      </span>
                      <div className="min-w-0">
                        <div className="truncate" style={{ color: checked ? "var(--text-bright)" : "var(--text-primary)" }}>
                          {n.translation?.title_zh || n.title}
                        </div>
                        <div className="text-[10.5px] mt-0.5" style={{ color: "var(--text-dim)" }}>
                          {n.source_name}
                        </div>
                      </div>
                    </button>
                  );
                })}
              </div>

              <input
                type="text"
                value={fusionPrompt}
                onChange={(e) => setFusionPrompt(e.target.value)}
                placeholder="可选：最想看它们合在一起对什么产生影响？"
                className="w-full px-3 py-1.5 text-xs rounded-xl border"
                style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)", color: "var(--text-bright)" }}
              />

              <div className="flex items-center justify-between gap-2 pt-1">
                <span className="text-[11px] technical" style={{ color: "var(--text-dim)" }}>
                  已选 {fusionSelected.length} / 4 条
                </span>
                <button
                  type="button"
                  disabled={actionBusy !== null || fusionSelected.length < 2}
                  onClick={handleStudioFusion}
                  className="px-3.5 py-1.5 rounded-xl text-xs font-semibold transition disabled:opacity-45"
                  style={{ background: "var(--text-bright)", color: "#111214" }}
                >
                  {actionBusy === "fusion" ? "合流推演中…" : "✦ 汇入 3D 画布推演"}
                </button>
              </div>
            </div>
          )}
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
                {whatIfEnabled ? "已隐藏高风险支线" : "换个前提试试"}
              </button>
              <button
                type="button"
                disabled={actionBusy !== null}
                onClick={handleSuggestForecasts}
                className="px-3 py-1.5 rounded-lg text-xs border transition hover:border-white/30"
                style={{ background: "var(--tone-beacon-bg)", borderColor: "rgba(217,199,158,0.32)", color: "var(--tone-beacon)" }}
              >
                {actionBusy === "suggest" ? "生成中…" : "+ 记一条后续看点"}
              </button>
              {graph && (
                <button
                  type="button"
                  onClick={() => {
                    const ok = exportDirectionCardPng(event, graph, forecasts);
                    setStatusMessage(
                      ok
                        ? "已导出高清未来走向图 PNG，可直接分享保存。"
                        : "当前浏览器环境不支持导出图片。",
                    );
                  }}
                  className="px-3 py-1.5 rounded-lg text-xs border transition hover:border-white/30"
                  style={{ background: "var(--bg-surface)", borderColor: "var(--border-default)", color: "var(--text-bright)" }}
                >
                  ↓ 导出走向图
                </button>
              )}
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
              {actionBusy === "dossier" ? "分析中…" : "✦ 综合多方报道看走向"}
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
              {actionBusy === "analyze" ? "分析中…" : "✦ 看看后续会怎样"}
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              setSelectedNodeId("nexus");
              setResetSignal((n) => n + 1);
            }}
            className="px-2.5 py-1.5 rounded-lg text-xs border"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}
          >
            复位视角
          </button>
          <button
            type="button"
            onClick={() => setInspectorOpen((v) => !v)}
            className="px-2.5 py-1.5 rounded-lg text-xs border"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}
          >
            {inspectorOpen ? "收起详情" : "看详情"}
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
              正在准备 3D 未来走向图…
            </div>
          ) : (
            <Lens3DCanvas
              nodes={nodes}
              edges={edges}
              selectedId={selectedNodeId}
              onSelect={(id) => {
                setSelectedNodeId(id);
                setFocusSignal((n) => n + 1);
                setInspectorOpen(true);
              }}
              removedImpactIds={removedImpactIds}
              emptyMessage="请点击左上角「切换新闻 ▾」选择任意一条新闻查看后续走向"
              resetSignal={resetSignal}
              focusSignal={focusSignal}
            />
          )}
        </div>

        {/* Right Matte-Glass Detail Panel (Zero internal "推理" / step-number leaks!) */}
        {inspectorOpen && (
          <aside
            aria-label="事件与走向详情面板"
            className="w-full lg:w-[370px] shrink-0 rounded-2xl border p-4 overflow-y-auto space-y-4"
            style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            {/* Always-Visible Mapped Global Market Assets Live Strip (Q1 Quant Anchor) */}
            {event && marketAssets.length > 0 && (
              <div
                aria-label="相关全球资产实时行情"
                className="p-3 rounded-xl border space-y-2"
                style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
              >
                <div className="flex items-center justify-between text-[11.5px]">
                  <span className="font-medium" style={{ color: "var(--text-bright)" }}>
                    📈 相关全球资产实时行情
                  </span>
                  <span style={{ color: "var(--text-dim)" }}>近 1 日涨跌</span>
                </div>
                <div className="grid grid-cols-2 gap-1.5">
                  {marketAssets.slice(0, 4).map((a) => {
                    const chg = a.change_1d_pct;
                    const color =
                      typeof chg === "number" && chg > 0
                        ? "var(--tone-pos)"
                        : typeof chg === "number" && chg < 0
                          ? "var(--tone-neg)"
                          : "var(--text-secondary)";
                    return (
                      <Link
                        key={a.ticker}
                        href={`/quant?ticker=${encodeURIComponent(a.ticker)}&tab=backtest`}
                        title="点击在量化工作台查看该标的历史回测"
                        className="px-2.5 py-1.5 rounded-lg border text-[11px] technical flex items-center justify-between gap-1.5 transition hover:border-white/25"
                        style={{ background: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
                      >
                        <div className="min-w-0">
                          <div className="font-semibold truncate" style={{ color: "var(--text-bright)" }}>
                            {a.ticker}
                          </div>
                          <div className="text-[10px] truncate" style={{ color: "var(--text-dim)" }}>
                            {a.name_zh}
                          </div>
                        </div>
                        <div className="text-right shrink-0">
                          <div style={{ color: "var(--text-primary)" }}>
                            {a.price !== null ? `$${a.price}` : "--"}
                          </div>
                          <div style={{ color }}>
                            {typeof chg === "number" ? (chg >= 0 ? `+${chg}%` : `${chg}%`) : "--"}
                          </div>
                        </div>
                      </Link>
                    );
                  })}
                </div>
              </div>
            )}

            {!selectedNode ? (
              <div className="text-xs py-8 text-center" style={{ color: "var(--text-dim)" }}>
                点击画布上的任意小球查看详情
              </div>
            ) : selectedNode.kind === "nexus" && event && analysis ? (
              <div className="space-y-4">
                <div>
                  <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>
                    ◎ 这件事本身
                  </div>
                  <h2 className="text-[15.5px] font-semibold mt-1 leading-snug" style={{ color: "var(--text-bright)" }}>
                    {event.title}
                  </h2>
                  <p className="text-[13px] mt-2 leading-relaxed" style={{ color: "var(--text-primary)" }}>
                    {event.summary}
                  </p>
                </div>

                {(analysis.analysis.background?.length || 0) > 0 && (
                  <div className="space-y-1.5 pt-3 border-t" style={{ borderColor: "var(--border-subtle)" }}>
                    <div className="text-xs font-medium" style={{ color: "var(--text-bright)" }}>发生前的情况</div>
                    {analysis.analysis.background!.map((b, i) => (
                      <p key={i} className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                        • {b.description}
                      </p>
                    ))}
                  </div>
                )}

                {(analysis.analysis.significance?.length || 0) > 0 && (
                  <div className="space-y-1.5 pt-3 border-t" style={{ borderColor: "var(--border-subtle)" }}>
                    <div className="text-xs font-medium" style={{ color: "var(--text-bright)" }}>为什么要这么干</div>
                    {analysis.analysis.significance!.map((s, i) => (
                      <p key={i} className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                        • {s.description}
                      </p>
                    ))}
                  </div>
                )}

                <div className="space-y-1.5 pt-3 border-t" style={{ borderColor: "var(--border-subtle)" }}>
                  <div className="text-xs font-medium" style={{ color: "var(--text-bright)" }}>这次具体变了什么</div>
                  {analysis.analysis.changes.map((c, i) => (
                    <p key={i} className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                      • {c.description}
                    </p>
                  ))}
                </div>

                {(analysis.analysis.verification_questions?.length || 0) > 0 && (
                  <div className="space-y-1.5 pt-3 border-t" style={{ borderColor: "var(--border-subtle)" }}>
                    <div className="text-xs font-medium" style={{ color: "var(--tone-beacon)" }}>接下来可以留意什么</div>
                    {analysis.analysis.verification_questions!.map((q, i) => (
                      <p key={i} className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                        {i + 1}. {q}
                      </p>
                    ))}
                  </div>
                )}
              </div>
            ) : selectedImpact ? (
              <div className="space-y-4">
                <div>
                  <div className="flex items-center justify-between text-[11px]">
                    <span style={{ color: "var(--text-dim)" }}>
                      {selectedImpact.level === "direct" ? "直接影响" : "延伸影响"}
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
                        ? "偏利好"
                        : selectedImpact.direction === "negative"
                          ? "有压力"
                          : "有好有坏"}
                    </span>
                  </div>
                  <h2 className="text-[15.5px] font-semibold mt-1" style={{ color: "var(--text-bright)" }}>
                    {selectedImpact.target}
                  </h2>
                  <p className="text-[13px] mt-1.5 leading-relaxed" style={{ color: "var(--text-primary)" }}>
                    {selectedImpact.description}
                  </p>
                </div>

                {/* Probabilistic Decay Meter (Never 100%, strictly decays across 1st -> 2nd -> 3rd layers) */}
                {typeof selectedNode?.probabilityPct === "number" && (
                  <div
                    className="p-3 rounded-xl border space-y-2"
                    style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
                  >
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-medium" style={{ color: "var(--text-bright)" }}>
                        预计发生概率（第 {selectedNode.layer} 层）
                      </span>
                      <span className="text-sm font-semibold technical" style={{ color: "var(--tone-beacon)" }}>
                        {selectedNode.probabilityPct}%
                      </span>
                    </div>
                    <div className="w-full h-1.5 rounded-full overflow-hidden" style={{ background: "rgba(255,255,255,0.08)" }}>
                      <div
                        className="h-full rounded-full transition-all"
                        style={{
                          width: `${selectedNode.probabilityPct}%`,
                          background:
                            selectedImpact.direction === "positive"
                              ? "var(--tone-pos)"
                              : selectedImpact.direction === "negative"
                                ? "var(--tone-neg)"
                                : "var(--tone-beacon)",
                        }}
                      />
                    </div>
                    <p className="text-[11px] leading-relaxed" style={{ color: "var(--text-dim)" }}>
                      {selectedNode.probFormula}
                    </p>
                    {event && (
                      <div className="flex items-center justify-between pt-1.5 border-t text-[11px]" style={{ borderColor: "var(--border-subtle)" }}>
                        <span style={{ color: "var(--text-dim)" }}>系统会自动留档，每 3 天复查验证</span>
                        <button
                          type="button"
                          disabled={actionBusy !== null}
                          onClick={async () => {
                            setActionBusy("track");
                            try {
                              await v2Api.recordAccuracyCheck({
                                event_id: event.id,
                                impact_id: selectedImpact.id,
                                check_interval_days: 3,
                              });
                              setStatusMessage(`已记录「${selectedImpact.target} (${selectedNode.probabilityPct}%)」到本地准确度追踪，3 天后自动核验并记录行情。`);
                            } catch (err) {
                              setError(errorMessage(err));
                            } finally {
                              setActionBusy(null);
                            }
                          }}
                          className="underline opacity-85 hover:opacity-100"
                          style={{ color: "var(--text-bright)" }}
                        >
                          {actionBusy === "track" ? "记录中…" : "⏱ 立即打点并采行情"}
                        </button>
                      </div>
                    )}
                  </div>
                )}

                <div
                  className="p-3 rounded-xl border space-y-1"
                  style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-subtle)" }}
                >
                  <div className="text-[11.5px] font-medium" style={{ color: "var(--text-bright)" }}>
                    为什么会有这个影响
                  </div>
                  <p className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                    {selectedImpact.reasoning || "结合这件事的直接变化与行业现状得出的判断。"}
                  </p>
                </div>

                {selectedImpact.uncertainties.length > 0 && (
                  <div className="space-y-1.5">
                    <div className="text-xs font-medium" style={{ color: "var(--text-bright)" }}>
                      什么情况下可能不会发生
                    </div>
                    {selectedImpact.uncertainties.map((u, i) => (
                      <p key={i} className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                        • {u}
                      </p>
                    ))}
                  </div>
                )}

                <div
                  className="p-3 rounded-xl border space-y-2.5"
                  style={{ background: "var(--bg-surface-inset)", borderColor: "var(--border-default)" }}
                >
                  <div className="text-xs font-medium" style={{ color: "var(--text-bright)" }}>
                    ✦ 顺着这条继续往后看
                  </div>
                  <textarea
                    rows={2}
                    value={focusQuestion}
                    onChange={(e) => setFocusQuestion(e.target.value)}
                    placeholder="想重点看哪方面？（可不填，比如“对上游供应商或价格有什么影响？”）"
                    className="w-full px-2.5 py-1.5 text-xs resize-none"
                  />
                  <button
                    type="button"
                    disabled={actionBusy !== null}
                    onClick={() => handleExpandImpact(selectedImpact.id)}
                    className="w-full py-2 rounded-lg text-xs font-medium transition"
                    style={{ background: "var(--text-bright)", color: "#111214" }}
                  >
                    {actionBusy === "expand" ? "正在往下延伸…" : "+ 展开后续 2 个变化"}
                  </button>
                </div>
              </div>
            ) : selectedForecast ? (
              <div className="space-y-3">
                <div className="text-[11px]" style={{ color: "var(--tone-beacon)" }}>
                  ◎ 后续观察看点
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
                  <div>参考官方来源：{selectedForecast.definition.source_name}</div>
                  <div>达到条件：≥ {selectedForecast.definition.rule.threshold} {selectedForecast.definition.rule.unit}</div>
                  <div>观察时长：{selectedForecast.definition.rule.window_days} 天</div>
                </div>
                <Link
                  href="/forecasts"
                  className="block text-center py-2 rounded-lg text-xs font-medium border hover:border-white/30"
                  style={{ borderColor: "var(--border-default)", color: "var(--text-bright)" }}
                >
                  去预测记录里查看 →
                </Link>
              </div>
            ) : selectedNode.kind === "history" && selectedNode.eventId ? (
              <div className="space-y-3">
                <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>
                  ◷ 以前发生过的相关事 · {String(selectedNode.meta?.date || "")}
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
                  点开看那件事的走向 →
                </button>
              </div>
            ) : (
              <div className="space-y-3">
                <div className="text-[11px]" style={{ color: "var(--text-dim)" }}>
                  {selectedNode.subtitle || "消息来源"}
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
                    打开原始报道 ↗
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
