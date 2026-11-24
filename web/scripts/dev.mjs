// Local dev launcher: share the repo-root .env (MIRA_INTERNAL_TOKEN, MIRA_SESSION_SECRET)
// with the Next dev server and all of its workers. Containers use compose env instead.
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const rootEnv = path.resolve(here, "..", "..", ".env");
if (existsSync(rootEnv)) process.loadEnvFile(rootEnv);
// No third-party usage telemetry from the CopilotKit runtime (traveller privacy).
process.env.COPILOTKIT_TELEMETRY_DISABLED ??= "true";

const nextBin = createRequire(import.meta.url).resolve("next/dist/bin/next");
const child = spawn(process.execPath, [nextBin, "dev", "-p", "3100", ...process.argv.slice(2)], {
  stdio: "inherit",
  env: process.env,
});
child.on("exit", (code) => process.exit(code ?? 1));
