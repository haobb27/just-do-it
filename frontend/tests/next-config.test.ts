import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); });

describe("same-origin proxy configuration", () => {
  it("defaults to the local backend and allows long analysis requests", async () => {
    vi.resetModules();
    vi.stubEnv("BACKEND_URL", undefined);
    const { default: config } = await import("../next.config");
    expect(await config.rewrites?.()).toEqual([{ source: "/api/v1/:path*", destination: "http://127.0.0.1:8000/api/v1/:path*" }]);
    expect(config.experimental?.proxyTimeout).toBeGreaterThanOrEqual(120_000);
    expect(config.output).toBe("standalone");
  });
  it("uses BACKEND_URL and strips a trailing slash", async () => {
    vi.resetModules();
    vi.stubEnv("BACKEND_URL", "http://backend:8000/");
    const { default: config } = await import("../next.config");
    expect(await config.rewrites?.()).toEqual([{ source: "/api/v1/:path*", destination: "http://backend:8000/api/v1/:path*" }]);
  });
});
