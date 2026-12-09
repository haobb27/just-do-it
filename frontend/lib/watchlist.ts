/** Browser-only personal Watchlist Radar store (SSR-safe to avoid hydration mismatches). */

const STORAGE_KEY = "futurelens.watchlist.v1";
const CHANGE_EVENT = "futurelens:watchlist-changed";

export const DEFAULT_WATCHLIST: string[] = ["OpenAI", "Google", "NVIDIA", "Anthropic"];

export function loadWatchlist(): string[] {
  if (typeof window === "undefined") return DEFAULT_WATCHLIST;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_WATCHLIST;
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return DEFAULT_WATCHLIST;
    return parsed
      .filter((x): x is string => typeof x === "string" && x.trim().length > 0)
      .map((x) => x.trim())
      .slice(0, 24);
  } catch {
    return DEFAULT_WATCHLIST;
  }
}

export function saveWatchlist(terms: string[]): string[] {
  const unique: string[] = [];
  const seen = new Set<string>();
  for (const raw of terms) {
    const clean = raw.trim();
    if (!clean) continue;
    const key = clean.toLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      unique.push(clean);
    }
  }
  const clipped = unique.slice(0, 24);
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(clipped));
      window.dispatchEvent(new CustomEvent(CHANGE_EVENT, { detail: clipped }));
    } catch {
      // Ignore storage quota errors
    }
  }
  return clipped;
}

export function toggleWatchTerm(term: string): string[] {
  const clean = term.trim();
  if (!clean) return loadWatchlist();
  const current = loadWatchlist();
  const exists = current.some((t) => t.toLowerCase() === clean.toLowerCase());
  const next = exists
    ? current.filter((t) => t.toLowerCase() !== clean.toLowerCase())
    : [clean, ...current];
  return saveWatchlist(next);
}

export function subscribeWatchlist(listener: (terms: string[]) => void): () => void {
  if (typeof window === "undefined") return () => {};
  const handler = () => listener(loadWatchlist());
  window.addEventListener(CHANGE_EVENT, handler);
  window.addEventListener("storage", handler);
  return () => {
    window.removeEventListener(CHANGE_EVENT, handler);
    window.removeEventListener("storage", handler);
  };
}

export function matchesWatchlist(text: string, terms: string[]): boolean {
  if (!terms.length) return true;
  const hay = (text || "").toLowerCase();
  return terms.some((t) => hay.includes(t.toLowerCase()));
}
