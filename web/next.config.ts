import type { NextConfig } from "next";

// No conversation telemetry leaves our stack.
process.env.COPILOTKIT_TELEMETRY_DISABLED = "true";

const nextConfig: NextConfig = {
  /* config options here */
  output: "standalone",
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
