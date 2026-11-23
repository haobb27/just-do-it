// @vitest-environment node
import path from "node:path";
import { readFile } from "node:fs/promises";
import { parseEnv } from "node:util";
import { NextRequest, NextResponse } from "next/server";
import { unstable_doesMiddlewareMatch } from "next/experimental/testing/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { config, proxy } from "../proxy";

// All credentials below are deliberately fake. No test reads the real .env.access.
vi.mock("node:fs/promises", async (importOriginal) => ({
  ...await importOriginal<typeof import("node:fs/promises")>(),
  readFile: vi.fn(),
}));
vi.mock("node:util", async (importOriginal) => {
  const actual = await importOriginal<typeof import("node:util")>();
  return { ...actual, parseEnv: vi.fn(actual.parseEnv) };
});

const USERNAME = "test-only-user";
const PASSWORD = "test-only-password-not-a-real-secret-0123456789";
const FILE_USERNAME = "fake-file-user";
const FILE_PASSWORD = "fake-file-password-not-a-real-secret-0123456789";
const ENV_KEYS = ["FUTURELENS_LOCAL_DEV", "DEMO_ACCESS_USERNAME", "DEMO_ACCESS_PASSWORD", "DEMO_ALLOWED_HOSTS", "ALLOWED_ORIGINS"] as const;
const fileMock = vi.mocked(readFile);
const parseMock = vi.mocked(parseEnv);

function basic(username = USERNAME, password = PASSWORD) {
  return `Basic ${Buffer.from(`${username}:${password}`, "utf8").toString("base64")}`;
}

function configureCredentials() {
  vi.stubEnv("DEMO_ACCESS_USERNAME", USERNAME);
  vi.stubEnv("DEMO_ACCESS_PASSWORD", PASSWORD);
}

function configureAll() {
  configureCredentials();
  vi.stubEnv("DEMO_ALLOWED_HOSTS", '["localhost","127.0.0.1","[::1]"]');
  vi.stubEnv("ALLOWED_ORIGINS", '["http://localhost:3000","http://127.0.0.1:3000"]');
}

function fakeFile(extra = "") {
  return `DEMO_ACCESS_USERNAME="${FILE_USERNAME}"\nDEMO_ACCESS_PASSWORD="${FILE_PASSWORD}"\n${extra}`;
}

function request(url = "/", options: {
  host?: string | null;
  authorization?: string;
  method?: string;
  headers?: HeadersInit;
} = {}) {
  const headers = new Headers(options.headers);
  const host = options.host === undefined ? "localhost:3000" : options.host;
  if (host !== null) headers.set("host", host);
  if (options.authorization !== undefined) headers.set("authorization", options.authorization);
  return new NextRequest(new URL(url, "http://localhost:3000"), { method: options.method ?? "GET", headers });
}

function expectProtectedHeaders(response: NextResponse) {
  expect(response.headers.get("cache-control")).toBe("no-store");
  expect(response.headers.get("x-content-type-options")).toBe("nosniff");
  expect(response.headers.get("x-frame-options")).toBe("DENY");
  expect(response.headers.get("content-security-policy")).toBe("frame-ancestors 'none'");
}

async function expectDenied(response: NextResponse, status: number, code: string) {
  expect(response.status).toBe(status);
  expectProtectedHeaders(response);
  expect(response.headers.get("content-type")).toContain("application/json");
  expect(response.headers.get("x-middleware-next")).toBeNull();
  const requestId = response.headers.get("x-request-id");
  expect(requestId).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  expect(response.headers.get("www-authenticate")).toBe(status === 401 ? 'Basic realm="FutureLens", charset="UTF-8"' : null);
  const text = await response.text();
  expect(JSON.parse(text)).toEqual({ error: { code, message: expect.any(String), request_id: requestId } });
  const output = text + JSON.stringify([...response.headers]);
  for (const secret of [USERNAME, PASSWORD, FILE_USERNAME, FILE_PASSWORD, basic(), basic(FILE_USERNAME, FILE_PASSWORD), ".env.access"]) {
    expect(output).not.toContain(secret);
  }
  return requestId;
}

async function expectAllowed(response: NextResponse) {
  expect(response.status).toBe(200);
  expect(response.headers.get("x-middleware-next")).toBe("1");
  expect(response.headers.get("www-authenticate")).toBeNull();
  expect(response.headers.get("authorization")).toBeNull();
  expectProtectedHeaders(response);
  expect(await response.text()).toBe("");
}

beforeEach(() => {
  for (const key of ENV_KEYS) vi.stubEnv(key, undefined);
  vi.stubEnv("FUTURELENS_LOCAL_DEV", "0");
  fileMock.mockReset().mockRejectedValue(Object.assign(new Error("Fake missing file"), { code: "ENOENT" }));
  parseMock.mockReset();
});

afterEach(() => vi.unstubAllEnvs());

describe("local development access", () => {
  beforeEach(() => vi.stubEnv("FUTURELENS_LOCAL_DEV", "1"));

  it("allows ordinary loopback startup without an environment switch", async () => {
    vi.stubEnv("FUTURELENS_LOCAL_DEV", undefined);
    await expectAllowed(await proxy(request("/api/v1/status")));
    expect(fileMock).not.toHaveBeenCalled();
    await expectDenied(await proxy(request("/", {
      headers: { "x-forwarded-host": "public.example.test" },
    })), 400, "HOST_FORBIDDEN");
  });

  it.each(["localhost:3000", "127.0.0.1:3000"]) ("allows %s without credentials", async (host) => {
    await expectAllowed(await proxy(request("/api/v1/status", { host, headers: { "x-forwarded-for": "127.0.0.1" } })));
    expect(fileMock).not.toHaveBeenCalled();
  });

  it.each([
    { host: "demo.example.test" },
    { headers: { "x-forwarded-host": "demo.example.test" } },
    { headers: { "x-forwarded-for": "198.51.100.5, 127.0.0.1" } },
    { headers: { "cf-connecting-ip": "198.51.100.5" } },
  ])("rejects nonlocal host or proxy headers", async (options) => {
    await expectDenied(await proxy(request("/", options as Parameters<typeof request>[1])), 400, "HOST_FORBIDDEN");
  });

  it("still checks write origins", async () => {
    await expectDenied(await proxy(request("/api/v1/demo", {
      method: "POST", headers: { origin: "https://demo.example.test" },
    })), 403, "ORIGIN_FORBIDDEN");
  });
});

describe("server-only access configuration", () => {
  it("fails closed when credentials and fallback file are missing", async () => {
    await expectDenied(await proxy(request()), 503, "ACCESS_NOT_CONFIGURED");
    expect(fileMock).toHaveBeenCalledWith(path.resolve(process.cwd(), "../.env.access"), "utf8");
  });

  it("does not use NEXT_PUBLIC credentials", async () => {
    vi.stubEnv("NEXT_PUBLIC_DEMO_ACCESS_USERNAME", USERNAME);
    vi.stubEnv("NEXT_PUBLIC_DEMO_ACCESS_PASSWORD", PASSWORD);
    await expectDenied(await proxy(request()), 503, "ACCESS_NOT_CONFIGURED");
  });

  it.each([
    ["DEMO_ACCESS_USERNAME", undefined],
    ["DEMO_ACCESS_USERNAME", ""],
    ["DEMO_ACCESS_USERNAME", "fake:user"],
    ["DEMO_ACCESS_USERNAME", "fake\nuser"],
    ["DEMO_ACCESS_PASSWORD", undefined],
    ["DEMO_ACCESS_PASSWORD", ""],
    ["DEMO_ACCESS_PASSWORD", "x".repeat(31)],
    ["DEMO_ACCESS_PASSWORD", "\u{20000}".repeat(31)],
    ["DEMO_ACCESS_PASSWORD", `${PASSWORD}\n`],
  ])("rejects missing or invalid %s credentials", async (key, value) => {
    configureCredentials();
    vi.stubEnv(key, value);
    await expectDenied(await proxy(request()), 503, "ACCESS_NOT_CONFIGURED");
  });

  it("accepts exactly 32 characters and password colons", async () => {
    configureCredentials();
    const password = `:${"x".repeat(31)}`;
    vi.stubEnv("DEMO_ACCESS_PASSWORD", password);
    await expectAllowed(await proxy(request("/", { authorization: basic(USERNAME, password) })));
  });

  it("parses the mocked fallback file without populating process.env", async () => {
    fileMock.mockResolvedValue(fakeFile('DEMO_ALLOWED_HOSTS=\'["demo.example.test"]\'\nALLOWED_ORIGINS=\'["https://demo.example.test"]\''));
    await expectAllowed(await proxy(request("/api/v1/demo", {
      host: "demo.example.test:443", authorization: basic(FILE_USERNAME, FILE_PASSWORD),
      method: "POST", headers: { origin: "https://demo.example.test" },
    })));
    expect(parseMock).toHaveBeenCalledOnce();
    for (const key of ENV_KEYS) expect(process.env[key]).toBe(key === "FUTURELENS_LOCAL_DEV" ? "0" : undefined);
  });

  it("applies per-field environment precedence, including intentionally empty values", async () => {
    fileMock.mockResolvedValue(fakeFile());
    vi.stubEnv("DEMO_ACCESS_USERNAME", USERNAME);
    await expectAllowed(await proxy(request("/", { authorization: basic(USERNAME, FILE_PASSWORD) })));
    vi.stubEnv("DEMO_ACCESS_PASSWORD", "");
    await expectDenied(await proxy(request()), 503, "ACCESS_NOT_CONFIGURED");
  });

  it("does not read the file when all four fields are set in the environment", async () => {
    configureAll();
    fileMock.mockRejectedValue(new Error(`Unreadable fake file containing ${FILE_PASSWORD}`));
    await expectAllowed(await proxy(request("/", { authorization: basic() })));
    expect(fileMock).not.toHaveBeenCalled();
  });

  it("environment hosts and origins override file values", async () => {
    fileMock.mockResolvedValue(fakeFile('DEMO_ALLOWED_HOSTS=\'["file.example.test"]\'\nALLOWED_ORIGINS=\'["https://file.example.test"]\''));
    vi.stubEnv("DEMO_ALLOWED_HOSTS", '["localhost"]');
    vi.stubEnv("ALLOWED_ORIGINS", '["http://localhost:3000"]');
    await expectAllowed(await proxy(request("/", {
      method: "POST", authorization: basic(FILE_USERNAME, FILE_PASSWORD), headers: { origin: "http://localhost:3000" },
    })));
    await expectDenied(await proxy(request("/", { host: "file.example.test" })), 400, "HOST_FORBIDDEN");
  });

  it.each(["EACCES", "EISDIR", "EIO"])("fails closed for file error %s", async (code) => {
    configureCredentials();
    fileMock.mockRejectedValue(Object.assign(new Error(FILE_PASSWORD), { code }));
    await expectDenied(await proxy(request()), 503, "ACCESS_NOT_CONFIGURED");
  });

  it("fails closed for parseEnv errors without exposing the error", async () => {
    fileMock.mockResolvedValue(fakeFile());
    parseMock.mockImplementationOnce(() => { throw new Error(FILE_PASSWORD); });
    await expectDenied(await proxy(request()), 503, "ACCESS_NOT_CONFIGURED");
  });

  it("rejects invalid JSON in the fallback file", async () => {
    fileMock.mockResolvedValue(fakeFile("DEMO_ALLOWED_HOSTS='[broken JSON]'"));
    await expectDenied(await proxy(request()), 503, "ACCESS_NOT_CONFIGURED");
  });

  it.each([
    ["DEMO_ALLOWED_HOSTS", ""], ["DEMO_ALLOWED_HOSTS", "localhost"],
    ["DEMO_ALLOWED_HOSTS", "null"], ["DEMO_ALLOWED_HOSTS", "{}"],
    ["DEMO_ALLOWED_HOSTS", '["localhost",1]'], ["DEMO_ALLOWED_HOSTS", '["*"]'],
    ["DEMO_ALLOWED_HOSTS", '["localhost:3000"]'], ["DEMO_ALLOWED_HOSTS", '["https://localhost"]'],
    ["DEMO_ALLOWED_HOSTS", '["::1"]'], ["DEMO_ALLOWED_HOSTS", '["[:::1]"]'],
    ["ALLOWED_ORIGINS", ""], ["ALLOWED_ORIGINS", "not-json"],
    ["ALLOWED_ORIGINS", "null"], ["ALLOWED_ORIGINS", '[false]'],
    ["ALLOWED_ORIGINS", '["*"]'], ["ALLOWED_ORIGINS", '["null"]'],
    ["ALLOWED_ORIGINS", '["https://demo.example.test/path"]'],
    ["ALLOWED_ORIGINS", '["https://user:password@demo.example.test"]'],
  ])("fails closed for malformed %s allowlists", async (key, value) => {
    configureCredentials();
    vi.stubEnv(key, value);
    await expectDenied(await proxy(request()), 503, "ACCESS_NOT_CONFIGURED");
  });

  it("does not silently replace explicit empty allowlists with defaults", async () => {
    configureCredentials();
    vi.stubEnv("DEMO_ALLOWED_HOSTS", "[]");
    await expectDenied(await proxy(request()), 400, "HOST_FORBIDDEN");
    vi.stubEnv("DEMO_ALLOWED_HOSTS", '["localhost"]');
    vi.stubEnv("ALLOWED_ORIGINS", "[]");
    await expectDenied(await proxy(request("/", {
      method: "POST", authorization: basic(), headers: { origin: "http://localhost:3000" },
    })), 403, "ORIGIN_FORBIDDEN");
  });

  it("rechecks runtime configuration instead of retaining stale credentials", async () => {
    configureCredentials();
    await expectAllowed(await proxy(request("/", { authorization: basic() })));
    vi.stubEnv("DEMO_ACCESS_PASSWORD", undefined);
    await expectDenied(await proxy(request("/", { authorization: basic() })), 503, "ACCESS_NOT_CONFIGURED");
  });
});

describe("Basic authentication on every route", () => {
  beforeEach(configureCredentials);

  it.each([
    "/", "/events/test-id", "/events/test-id/analysis", "/api/v1", "/api/v1/status", "/api/v1/demo",
    "/_next/static/chunks/app.js", "/_next/static/css/app.css", "/_next/image?url=%2Flogo.png&w=64&q=75",
    "/_next/data/test-build/events/test-id.json", "/events/test-id?_rsc=test", "/events/test-id.rsc",
    "/favicon.ico", "/robots.txt", "/public-image.svg", "/unknown/deep/path",
  ])("matches and protects %s, including authenticated follow-up requests", async (url) => {
    const headers = { rsc: "1", "next-router-prefetch": "1", "next-router-state-tree": "[]", "x-middleware-subrequest": "middleware:proxy" };
    expect(unstable_doesMiddlewareMatch({ config, nextConfig: {}, url, headers })).toBe(true);
    await expectDenied(await proxy(request(url, { headers })), 401, "ACCESS_UNAUTHORIZED");
    await expectAllowed(await proxy(request(url, { headers, authorization: basic() })));
  });

  it.each([
    undefined, "", "Bearer fake-token", "Basic", "Basic !!!!", "Basic dTpw====", "Basic dT=pw",
    "Basic dTpw\tdTpw", "Basic dTpw,dTpw", "Basic dTpw-___", "Basic dTpw=", "Basic YTo",
    "Basic YTo==", "Basic YTq=", // Non-canonical pad bits decode to the same bytes as YTo=.
    `Basic ${Buffer.from("no-colon").toString("base64")}`,
    `Basic ${Buffer.from(":password").toString("base64")}`,
    `Basic ${Buffer.from([0x75, 0x3a, 0xc3, 0x28]).toString("base64")}`, // Invalid UTF-8.
    basic("wrong-user"), basic(USERNAME, "wrong-password"), basic(USERNAME, PASSWORD.toUpperCase()),
    basic(`\ufeff${USERNAME}`), basic(USERNAME, `${PASSWORD}\u0000`),
  ])("rejects missing, incorrect, or malformed credentials %#", async (authorization) => {
    await expectDenied(await proxy(request("/", { authorization })), 401, "ACCESS_UNAUTHORIZED");
  });

  it("rejects noncanonical base64 even when it decodes to the correct credentials", async () => {
    const password = "x".repeat(32);
    vi.stubEnv("DEMO_ACCESS_PASSWORD", password);
    const canonical = basic(USERNAME, password).slice(6);
    expect(canonical.endsWith("=")).toBe(true);
    const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    const changedPadBits = canonical.slice(0, -2) + alphabet[alphabet.indexOf(canonical.at(-2)!) + 1] + "=";
    for (const token of [canonical.slice(0, -1), `${canonical}=`, changedPadBits, `${canonical.slice(0, 4)} ${canonical.slice(4)}`]) {
      expect(Buffer.from(token, "base64").toString("utf8")).toBe(`${USERNAME}:${password}`);
      await expectDenied(await proxy(request("/", { authorization: `Basic ${token}` })), 401, "ACCESS_UNAUTHORIZED");
    }
  });

  it("does not replace invalid UTF-8 bytes with a matching replacement character", async () => {
    vi.stubEnv("DEMO_ACCESS_USERNAME", "fake-\ufffd-user");
    const invalid = Buffer.concat([Buffer.from("fake-"), Buffer.from([0xff]), Buffer.from(`-user:${PASSWORD}`)]);
    expect(invalid.toString("utf8")).toBe(`fake-\ufffd-user:${PASSWORD}`);
    await expectDenied(await proxy(request("/", { authorization: `Basic ${invalid.toString("base64")}` })), 401, "ACCESS_UNAUTHORIZED");
  });

  it("accepts UTF-8 credentials and case-insensitive Basic scheme", async () => {
    const username = "测试用户";
    const password = "仅供测试".repeat(8);
    vi.stubEnv("DEMO_ACCESS_USERNAME", username);
    vi.stubEnv("DEMO_ACCESS_PASSWORD", password);
    await expectAllowed(await proxy(request("/", { authorization: basic(username, password).replace("Basic", "bAsIc") })));
  });

  it("continues without modifying or echoing Authorization for rewrites", async () => {
    const next = vi.spyOn(NextResponse, "next");
    const req = request("/api/v1/status", { authorization: basic() });
    const response = await proxy(req);
    expect(next).toHaveBeenCalledExactlyOnceWith();
    expect(req.headers.get("authorization")).toBe(basic());
    expect(JSON.stringify([...response.headers])).not.toContain(basic());
    expect(response.headers.get("x-middleware-override-headers")).toBeNull();
    await expectAllowed(response);
  });
});

describe("raw Host allowlist", () => {
  beforeEach(configureCredentials);

  it.each(["localhost", "localhost:3000", "127.0.0.1", "127.0.0.1:65535", "[::1]", "[::1]:3000"])("accepts %s", async (host) => {
    await expectAllowed(await proxy(request("/", { host, authorization: basic(), headers: { "x-forwarded-host": "evil.example.test" } })));
  });

  it.each([
    null, "", "evil.example.test", "localhost.evil.example.test", "evil-localhost", "LOCALHOST", "localhost.",
    "localhost,evil.example.test", "localhost, localhost", "localhost evil.example.test", "localhost/path", "localhost?x=1",
    "localhost#fragment", "user@localhost", "http://localhost", "localhost\\evil.example.test", "local%68ost",
    "localhost:", "localhost:abc", "localhost:65536", "localhost:3000:80", "localhost:+3000",
    "::1", "::1:3000", "[::1", "[::1]extra", "[::1]:", "[:::1]", "[::1%25zone]", "[127.0.0.1]",
    "127.1", "127.000.0.1", "2130706433",
  ])("rejects forged or malformed Host %# despite trusted-looking URL/forwarded headers", async (host) => {
    await expectDenied(await proxy(request("/", {
      host, authorization: basic(), headers: { "x-forwarded-host": "localhost:3000", forwarded: "host=localhost:3000" },
    })), 400, "HOST_FORBIDDEN");
  });

  it("accepts an exact custom hostname/IPv6 literal, stripping only ports", async () => {
    vi.stubEnv("DEMO_ALLOWED_HOSTS", '["demo.example.test","[2001:db8::1]"]');
    for (const host of ["demo.example.test:8443", "[2001:db8::1]:8443"]) {
      await expectAllowed(await proxy(request("/", { host, authorization: basic() })));
    }
    await expectDenied(await proxy(request("/", { host: "[2001:0db8::1]", authorization: basic() })), 400, "HOST_FORBIDDEN");
  });
});

describe("Origin checks after authentication", () => {
  beforeEach(configureCredentials);

  it.each(["POST", "PUT", "PATCH", "DELETE", "PROPFIND"])("rejects cross-site %s requests", async (method) => {
    await expectDenied(await proxy(request("/api/v1/demo", {
      method, authorization: basic(), headers: { origin: "https://evil.example.test" },
    })), 403, "ORIGIN_FORBIDDEN");
  });

  it("authenticates before reporting cross-site Origin errors", async () => {
    await expectDenied(await proxy(request("/api/v1/demo", {
      method: "POST", headers: { origin: "https://evil.example.test" },
    })), 401, "ACCESS_UNAUTHORIZED");
  });

  it.each(["http://localhost:3000", "http://127.0.0.1:3000"])("allows configured same-origin writes from %s", async (origin) => {
    await expectAllowed(await proxy(request("/api/v1/demo", {
      method: "POST", authorization: basic(), headers: { origin },
    })));
  });

  it.each(["", "null", "http://localhost:3001", "https://localhost:3000", "http://localhost:3000/", "http://localhost:3000.evil.test", "http://LOCALHOST:3000", "http://localhost:3000, https://evil.test"])("compares Origin exactly: %#", async (origin) => {
    await expectDenied(await proxy(request("/api/v1/demo", {
      method: "POST", authorization: basic(), headers: { origin },
    })), 403, "ORIGIN_FORBIDDEN");
  });

  it("allows authenticated scripts without Origin", async () => {
    await expectAllowed(await proxy(request("/api/v1/demo", { method: "POST", authorization: basic() })));
  });

  it.each(["GET", "HEAD", "OPTIONS"])("still authenticates %s without applying write Origin restrictions", async (method) => {
    const options = { method, headers: { origin: "https://evil.example.test" } };
    await expectDenied(await proxy(request("/api/v1/status", options)), 401, "ACCESS_UNAUTHORIZED");
    await expectAllowed(await proxy(request("/api/v1/status", { ...options, authorization: basic() })));
  });
});

describe("private, consistent denial responses", () => {
  it("generates fresh UUIDs rather than echoing caller request IDs", async () => {
    configureCredentials();
    const req = request("/", { headers: { "x-request-id": "caller-controlled-id" } });
    const first = await expectDenied(await proxy(req), 401, "ACCESS_UNAUTHORIZED");
    const second = await expectDenied(await proxy(req), 401, "ACCESS_UNAUTHORIZED");
    expect(first).not.toBe(second);
    expect(first).not.toBe("caller-controlled-id");
  });

  it("does not log credentials, configuration, or thrown file/parser errors", async () => {
    const logs = ["log", "warn", "error", "info", "debug"] as const;
    const spies = logs.map((method) => vi.spyOn(console, method).mockImplementation(() => {}));
    fileMock.mockRejectedValue(new Error(`${FILE_USERNAME}:${FILE_PASSWORD}`));
    await expectDenied(await proxy(request()), 503, "ACCESS_NOT_CONFIGURED");
    configureAll();
    await expectDenied(await proxy(request("/", { authorization: basic(USERNAME, FILE_PASSWORD) })), 401, "ACCESS_UNAUTHORIZED");
    await expectDenied(await proxy(request("/", { host: "evil.example.test", authorization: basic() })), 400, "HOST_FORBIDDEN");
    await expectDenied(await proxy(request("/", {
      method: "POST", authorization: basic(), headers: { origin: "https://evil.example.test" },
    })), 403, "ORIGIN_FORBIDDEN");
    await expectAllowed(await proxy(request("/", { authorization: basic() })));
    for (const spy of spies) expect(spy).not.toHaveBeenCalled();
  });
});
