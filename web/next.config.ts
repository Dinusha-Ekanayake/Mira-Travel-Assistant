import path from "node:path";

import { loadEnvConfig } from "@next/env";
import type { NextConfig } from "next";

// Local dev shares the repo-root .env with the API (MIRA_INTERNAL_TOKEN, MIRA_SESSION_SECRET).
// In containers that file is not in the build context; compose sets the variables instead.
loadEnvConfig(path.resolve(process.cwd(), ".."), process.env.NODE_ENV !== "production");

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
