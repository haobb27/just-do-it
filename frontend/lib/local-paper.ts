/** Browser-local personal Paper Portfolio storage for public visitors (zero cross-user interference). */
import type { PaperPositionItem, PaperPositionsResponse } from "./v2-api";

const STORAGE_KEY = "futurelens.local_paper_positions.v1";

export function isLocalPaperId(id: string): boolean {
  return id.startsWith("local:");
}

export function loadLocalPaperPositions(): PaperPositionItem[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((x) => x && typeof x.id === "string" && typeof x.ticker === "string");
  } catch {
    return [];
  }
}

export function saveLocalPaperPositions(items: PaperPositionItem[]): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(items.slice(0, 100)));
  } catch {
    // Ignore storage quota errors
  }
}

export function computeLocalPnl(
  side: "long" | "short",
  entryPrice: number,
  refPrice: number,
  notionalUsd: number,
): { pnl_pct: number; pnl_usd: number } {
  if (entryPrice <= 0 || refPrice <= 0) return { pnl_pct: 0, pnl_usd: 0 };
  const raw = ((refPrice - entryPrice) / entryPrice) * 100;
  const pnl_pct = Math.round((side === "long" ? raw : -raw) * 100) / 100;
  const pnl_usd = Math.round(notionalUsd * (pnl_pct / 100) * 100) / 100;
  return { pnl_pct, pnl_usd };
}

export function createLocalPaperPosition(params: {
  ticker: string;
  name_zh: string;
  sector: string;
  currency: string;
  entry_price: number;
  side: "long" | "short";
  notional_usd: number;
  event_id?: string | null;
  event_title?: string | null;
  predicted_probability?: number;
  target_hold_days?: number;
  notes?: string | null;
}): PaperPositionItem {
  const id = `local:${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  const item: PaperPositionItem = {
    id,
    event_id: params.event_id ?? null,
    event_title: params.event_title ?? "",
    ticker: params.ticker.toUpperCase(),
    name_zh: params.name_zh || params.ticker.toUpperCase(),
    sector: params.sector || "全球资产",
    currency: params.currency || "USD",
    side: params.side,
    notional_usd: Math.round(params.notional_usd * 100) / 100,
    predicted_probability: params.predicted_probability ?? 65,
    target_hold_days: params.target_hold_days ?? 3,
    entry_price: Math.round(params.entry_price * 100) / 100,
    current_price: Math.round(params.entry_price * 100) / 100,
    exit_price: null,
    pnl_pct: 0,
    pnl_usd: 0,
    status: "open",
    notes: params.notes ? `[本机模拟] ${params.notes}` : "[本机模拟] 仅保存在当前浏览器",
    created_at: new Date().toISOString(),
    closed_at: null,
  };
  const existing = loadLocalPaperPositions();
  saveLocalPaperPositions([item, ...existing]);
  return item;
}

export function closeLocalPaperPosition(id: string, exitPrice: number): PaperPositionItem | null {
  const existing = loadLocalPaperPositions();
  let updated: PaperPositionItem | null = null;
  const next = existing.map((pos) => {
    if (pos.id !== id) return pos;
    const { pnl_pct, pnl_usd } = computeLocalPnl(pos.side, pos.entry_price, exitPrice, pos.notional_usd);
    updated = {
      ...pos,
      status: "closed",
      exit_price: Math.round(exitPrice * 100) / 100,
      current_price: Math.round(exitPrice * 100) / 100,
      pnl_pct,
      pnl_usd,
      closed_at: new Date().toISOString(),
    };
    return updated;
  });
  saveLocalPaperPositions(next);
  return updated;
}

export function deleteLocalPaperPosition(id: string): void {
  const existing = loadLocalPaperPositions();
  saveLocalPaperPositions(existing.filter((p) => p.id !== id));
}

export function mergeServerAndLocalPaper(
  server: PaperPositionsResponse | null,
  livePriceMap: Record<string, number>,
): PaperPositionsResponse {
  const localRaw = loadLocalPaperPositions();
  const localMarked = localRaw.map((pos) => {
    if (pos.status === "closed") return pos;
    const live = livePriceMap[pos.ticker];
    if (typeof live === "number" && live > 0) {
      const { pnl_pct, pnl_usd } = computeLocalPnl(pos.side, pos.entry_price, live, pos.notional_usd);
      return { ...pos, current_price: Math.round(live * 100) / 100, pnl_pct, pnl_usd };
    }
    return pos;
  });

  const serverItems = server?.items ?? [];
  const allItems = [...localMarked, ...serverItems];
  const openItems = allItems.filter((x) => x.status === "open");
  const closedItems = allItems.filter((x) => x.status === "closed");

  const unrealized_pnl_usd = Math.round(openItems.reduce((acc, x) => acc + x.pnl_usd, 0) * 100) / 100;
  const realized_pnl_usd = Math.round(closedItems.reduce((acc, x) => acc + x.pnl_usd, 0) * 100) / 100;
  const total_pnl_usd = Math.round((unrealized_pnl_usd + realized_pnl_usd) * 100) / 100;
  const active_notional_usd = Math.round(openItems.reduce((acc, x) => acc + x.notional_usd, 0) * 100) / 100;
  const closedWins = closedItems.filter((x) => x.pnl_pct > 0).length;
  const closed_win_rate_pct = closedItems.length > 0 ? Math.round((closedWins / closedItems.length) * 1000) / 10 : null;

  return {
    as_of: server?.as_of ?? new Date().toISOString(),
    summary: {
      total_positions: allItems.length,
      open_count: openItems.length,
      closed_count: closedItems.length,
      active_notional_usd,
      unrealized_pnl_usd,
      realized_pnl_usd,
      total_pnl_usd,
      closed_win_rate_pct,
    },
    items: allItems,
  };
}
