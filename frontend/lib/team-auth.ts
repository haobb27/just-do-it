/** Session-scoped team passcode storage for hidden internal moderation routes. */

const TEAM_STORAGE_KEY = "futurelens.team_key.v1";
const TEAM_EVENT = "futurelens:team-changed";

export function loadTeamKey(): string {
  if (typeof window === "undefined") return "";
  try {
    return window.sessionStorage.getItem(TEAM_STORAGE_KEY) || "";
  } catch {
    return "";
  }
}

export function saveTeamKey(key: string): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.setItem(TEAM_STORAGE_KEY, key.trim());
    window.dispatchEvent(new CustomEvent(TEAM_EVENT));
  } catch {
    // Ignore storage errors
  }
}

export function clearTeamKey(): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.removeItem(TEAM_STORAGE_KEY);
    window.dispatchEvent(new CustomEvent(TEAM_EVENT));
  } catch {
    // Ignore storage errors
  }
}

export function subscribeTeamAuth(listener: (unlocked: boolean) => void): () => void {
  if (typeof window === "undefined") return () => {};
  const handler = () => listener(Boolean(loadTeamKey()));
  window.addEventListener(TEAM_EVENT, handler);
  return () => window.removeEventListener(TEAM_EVENT, handler);
}

export function getTeamHeaders(): Record<string, string> {
  const key = loadTeamKey().trim();
  return key ? { "X-Team-Key": key } : {};
}
