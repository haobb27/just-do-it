import { createHash, randomUUID, timingSafeEqual } from "node:crypto";
import { readFile } from "node:fs/promises";
import { isIP } from "node:net";
import path from "node:path";
import { parseEnv, TextDecoder } from "node:util";
import { NextResponse, type NextRequest } from "next/server";
import type { ErrorEnvelope } from "./lib/types";

const ACCESS_KEYS = [
  "DEMO_ACCESS_USERNAME",
  "DEMO_ACCESS_PASSWORD",
  "DEMO_ALLOWED_HOSTS",
  "ALLOWED_ORIGINS",
] as const;
const LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);
const LOOPBACK_PEERS = new Set(["127.0.0.1", "::1", "::ffff:127.0.0.1"]);
const LOCAL_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"];
const CONTROL_CHARACTERS = /[\u0000-\u001f\u007f]/;

// Validate the original authority, preserving spelling/case and IPv6 brackets.
// Never normalize through URL or trust forwarded headers for the Host check.
function hostnameFromHost(host: string | null): string | null {
  if (!host || CONTROL_CHARACTERS.test(host)) return null;
  const match = host.startsWith("[")
    ? /^(\[[0-9a-fA-F:.]+\])(?::([0-9]{1,5}))?$/.exec(host)
    : /^([^:]+)(?::([0-9]{1,5}))?$/.exec(host);
  if (!match || (match[2] !== undefined && Number(match[2]) > 65535)) return null;

  const hostname = match[1];
  if (hostname.startsWith("[")) {
    return isIP(hostname.slice(1, -1)) === 6 ? hostname : null;
  }
  if (hostname.length > 253 || !hostname.split(".").every((label) =>
    /^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$/.test(label),
  )) return null;
  if (/^[0-9.]+$/.test(hostname) && isIP(hostname) !== 4) return null;
  return hostname;
}

function stringList(value: string | undefined, defaults: string[], valid: (entry: string) => boolean): string[] {
  const entries: unknown = value === undefined ? defaults : JSON.parse(value);
  if (!Array.isArray(entries) || !entries.every((entry) => typeof entry === "string" && valid(entry))) {
    throw new Error("Invalid access configuration");
  }
  return entries;
}

function isOrigin(value: string): boolean {
  try {
    const url = new URL(value);
    return (url.protocol === "http:" || url.protocol === "https:") && url.origin === value;
  } catch {
    return false;
  }
}

// Request-time, server-only reads: no build-time secret capture or process.env mutation.
async function readAccessConfig() {
  try {
    const environment = Object.fromEntries(ACCESS_KEYS.map((key) => [key, process.env[key]]));
    let file: ReturnType<typeof parseEnv> = {};
    if (ACCESS_KEYS.some((key) => environment[key] === undefined)) {
      try {
        file = parseEnv(await readFile(path.resolve(process.cwd(), "../.env.access"), "utf8"));
      } catch (error) {
        if (!(error && typeof error === "object" && "code" in error && error.code === "ENOENT")) throw error;
      }
    }
    const value = (key: typeof ACCESS_KEYS[number]) => environment[key] ?? file[key];
    const username = value("DEMO_ACCESS_USERNAME");
    const password = value("DEMO_ACCESS_PASSWORD");
    if (!username || username.includes(":") || CONTROL_CHARACTERS.test(username)
      || !password || [...password].length < 32 || CONTROL_CHARACTERS.test(password)) return null;

    const hosts = stringList(value("DEMO_ALLOWED_HOSTS"), ["localhost", "127.0.0.1", "[::1]"],
      (host) => hostnameFromHost(host) === host);
    const origins = stringList(value("ALLOWED_ORIGINS"), ["http://localhost:3000", "http://127.0.0.1:3000"], isOrigin);
    return { credentialDigest: digest(`${username}:${password}`), hosts, origins };
  } catch {
    // Do not expose parse errors, file contents, credentials, or filesystem paths.
    return null;
  }
}

function digest(value: string): Buffer {
  return createHash("sha256").update(value, "utf8").digest();
}

function authorized(header: string | null, expectedDigest: Buffer): boolean {
  const match = header && /^Basic ([A-Za-z0-9+/]+={0,2})$/i.exec(header);
  if (!match || match[1].length % 4 !== 0) return false;
  try {
    const bytes = Buffer.from(match[1], "base64");
    // Buffer's decoder is permissive; require canonical padding and pad bits.
    if (bytes.toString("base64") !== match[1]) return false;
    const credentials = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
    if (credentials.indexOf(":") < 1 || CONTROL_CHARACTERS.test(credentials)) return false;
    return timingSafeEqual(digest(credentials), expectedDigest);
  } catch {
    return false;
  }
}

function protectResponse(response: NextResponse): NextResponse {
  response.headers.set("Cache-Control", "no-store");
  response.headers.set("X-Content-Type-Options", "nosniff");
  if (process.env.FUTURELENS_ALLOW_HF_IFRAME === "1") {
    response.headers.set("Content-Security-Policy", "frame-ancestors 'self' https://huggingface.co https://*.hf.space");
  } else {
    response.headers.set("X-Frame-Options", "DENY");
    response.headers.set("Content-Security-Policy", "frame-ancestors 'none'");
  }
  return response;
}

function reject(status: number, code: string, message: string): NextResponse {
  const requestId = randomUUID();
  const body: ErrorEnvelope = { error: { code, message, request_id: requestId } };
  const response = protectResponse(NextResponse.json(body, { status }));
  response.headers.set("X-Request-ID", requestId);
  if (status === 401) response.headers.set("WWW-Authenticate", 'Basic realm="FutureLens", charset="UTF-8"');
  return response;
}

export async function proxy(request: NextRequest) {
  const host = hostnameFromHost(request.headers.get("host"));
  if (process.env.FUTURELENS_PUBLIC_OPEN === "1") {
    if (!host) return reject(400, "HOST_FORBIDDEN", "Invalid host header.");
    const rawHost = request.headers.get("host") ?? host;
    return allowOrigin(request, [...LOCAL_ORIGINS, `https://${rawHost}`, `http://${rawHost}`]);
  }
  const localMode = process.env.FUTURELENS_LOCAL_DEV;
  if (localMode === "1" || (localMode !== "0" && host !== null && LOOPBACK_HOSTS.has(host))) {
    const forwardedHost = hostnameFromHost(request.headers.get("x-forwarded-host") ?? host);
    const forwardedFor = request.headers.get("x-forwarded-for") ?? "127.0.0.1";
    if (!host || !LOOPBACK_HOSTS.has(host) || !forwardedHost || !LOOPBACK_HOSTS.has(forwardedHost)
      || !forwardedFor.split(",").every((peer) => LOOPBACK_PEERS.has(peer.trim()))
      || request.headers.has("forwarded") || request.headers.has("cf-connecting-ip")) {
      return reject(400, "HOST_FORBIDDEN", "Local development requires a loopback address.");
    }
    return allowOrigin(request, [...LOCAL_ORIGINS, `http://${request.headers.get("host")}`]);
  }

  const access = await readAccessConfig();
  if (!access) return reject(503, "ACCESS_NOT_CONFIGURED", "Demo access is not configured.");

  if (!host || !access.hosts.includes(host)) return reject(400, "HOST_FORBIDDEN", "Host is not allowed.");
  if (!authorized(request.headers.get("authorization"), access.credentialDigest)) {
    return reject(401, "ACCESS_UNAUTHORIZED", "Valid demo credentials are required.");
  }

  return allowOrigin(request, access.origins);
}

function allowOrigin(request: NextRequest, origins: string[]): NextResponse {
  const origin = request.headers.get("origin");
  if (!["GET", "HEAD", "OPTIONS"].includes(request.method) && origin !== null && !origins.includes(origin)) {
    return reject(403, "ORIGIN_FORBIDDEN", "Origin is not allowed.");
  }

  // Do not copy request headers to response headers or remove Authorization:
  // NextResponse.next() preserves it for the existing API rewrites.
  return protectResponse(NextResponse.next());
}

// No static, API, RSC/data, prefetch, or public-asset exclusions.
export const config = { matcher: "/:path*" };
