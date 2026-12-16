import type { NextConfig } from "next";

// No conversation telemetry leaves our stack.
process.env.COPILOTKIT_TELEMETRY_DISABLED = "true";

// Script and style sources are left to the framework: Next.js and CopilotKit inject inline
// bootstrap scripts and styles, so a script-src/style-src policy would need nonces on
// every page. These directives stop framing, base-tag and form hijacking and plugins.
const CONTENT_SECURITY_POLICY = [
  "frame-ancestors 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "object-src 'none'",
].join("; ");

const SECURITY_HEADERS = [
  { key: "Content-Security-Policy", value: CONTENT_SECURITY_POLICY },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
];

const NO_STORE = [{ key: "Cache-Control", value: "no-store" }];

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  headers() {
    return [
      { source: "/:path*", headers: SECURITY_HEADERS },
      // Staff pages and data are per-user and must never be cached by a browser or proxy.
      { source: "/staff", headers: NO_STORE },
      { source: "/staff/:path*", headers: NO_STORE },
      { source: "/api/staff/:path*", headers: NO_STORE },
    ];
  },
  cacheComponents: true,
  // Local tooling (Playwright) loads the dev server via 127.0.0.1.
  allowedDevOrigins: ["127.0.0.1"],
  partialPrefetching: true,
  reactCompiler: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
