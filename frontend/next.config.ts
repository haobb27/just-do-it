import type { NextConfig } from "next";

const backendUrl = (process.env.BACKEND_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");

const nextConfig: NextConfig = {
  output: "standalone",
  generateBuildId: async () => process.env.FUTURELENS_REVISION || null,
  poweredByHeader: false,
  // Ingestion/model calls can exceed Next's default 30-second proxy deadline.
  experimental: { proxyTimeout: 190_000 },
  async rewrites() {
    return [{ source: "/api/v1/:path*", destination: `${backendUrl}/api/v1/:path*` }];
  },
};

export default nextConfig;
