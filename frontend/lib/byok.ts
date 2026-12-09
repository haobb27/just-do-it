/** Browser-only BYOK model configuration. Never persisted on the server. */

export interface ByokConfig {
  enabled: boolean;
  presetId: string;
  label: string;
  baseUrl: string;
  model: string;
  apiKey: string;
}

const STORAGE_KEY = "futurelens.byok.v1";
const CHANGE_EVENT = "futurelens:byok-changed";

export const EMPTY_BYOK: ByokConfig = {
  enabled: false,
  presetId: "deepseek-flash",
  label: "服务端默认模型",
  baseUrl: "https://api.deepseek.com/v1",
  model: "deepseek-flash",
  apiKey: "",
};

export function loadByokConfig(): ByokConfig {
  if (typeof window === "undefined") return EMPTY_BYOK;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return EMPTY_BYOK;
    const parsed = JSON.parse(raw) as Partial<ByokConfig>;
    return {
      enabled: Boolean(parsed.enabled),
      presetId: typeof parsed.presetId === "string" ? parsed.presetId : EMPTY_BYOK.presetId,
      label: typeof parsed.label === "string" ? parsed.label : EMPTY_BYOK.label,
      baseUrl: typeof parsed.baseUrl === "string" ? parsed.baseUrl : EMPTY_BYOK.baseUrl,
      model: typeof parsed.model === "string" ? parsed.model : EMPTY_BYOK.model,
      apiKey: typeof parsed.apiKey === "string" ? parsed.apiKey : "",
    };
  } catch {
    return EMPTY_BYOK;
  }
}

export function saveByokConfig(config: ByokConfig): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
    window.dispatchEvent(new CustomEvent(CHANGE_EVENT, { detail: config }));
  } catch {
    // Ignore private-browsing storage quota errors
  }
}

export function clearByokConfig(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(STORAGE_KEY);
    window.dispatchEvent(new CustomEvent(CHANGE_EVENT, { detail: EMPTY_BYOK }));
  } catch {
    // Ignore storage errors
  }
}

export function subscribeByokChange(listener: (config: ByokConfig) => void): () => void {
  if (typeof window === "undefined") return () => {};
  const handler = () => listener(loadByokConfig());
  window.addEventListener(CHANGE_EVENT, handler);
  window.addEventListener("storage", handler);
  return () => {
    window.removeEventListener(CHANGE_EVENT, handler);
    window.removeEventListener("storage", handler);
  };
}

export function getByokHeaders(): Record<string, string> {
  const cfg = loadByokConfig();
  if (!cfg.enabled || !cfg.baseUrl.trim() || !cfg.model.trim()) return {};
  const headers: Record<string, string> = {
    "X-LLM-Base-URL": cfg.baseUrl.trim(),
    "X-LLM-Model": cfg.model.trim(),
  };
  if (cfg.apiKey.trim()) {
    headers["X-LLM-API-Key"] = cfg.apiKey.trim();
  }
  return headers;
}
