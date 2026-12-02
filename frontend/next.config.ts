import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  allowedDevOrigins: [
    "127.0.0.1",
    ...(process.env.DEV_ALLOWED_ORIGINS?.split(",").map((origin) => origin.trim()).filter(Boolean) ?? []),
  ],
  async rewrites() {
    const target = (process.env.LOCAL_API_PROXY_TARGET || process.env.API_PROXY_TARGET || "http://127.0.0.1:8000").replace(/\/+$/, "");
    return [{ source: "/api/v1/:path*", destination: `${target}/api/v1/:path*` }];
  },
  images: {
    unoptimized: true,
  },
  devIndicators: false,
};

export default nextConfig;
