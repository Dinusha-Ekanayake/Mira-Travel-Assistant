// Serves the production build the way the container does: the standalone server that
// `output: "standalone"` produces, with the static files and public/ copied beside it.
// `next start` does not support standalone output. Like the dev launcher, it shares the
// repo-root .env when there is one; containers use compose env instead.
import { spawn } from "node:child_process";
import { cpSync, existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const web = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const standalone = path.join(web, ".next", "standalone");
const server = path.join(standalone, "server.js");
if (!existsSync(server)) {
  console.error("No production build found. Run `npm run build` first.");
  process.exit(1);
}
cpSync(path.join(web, ".next", "static"), path.join(standalone, ".next", "static"), {
  recursive: true,
});
if (existsSync(path.join(web, "public"))) {
  cpSync(path.join(web, "public"), path.join(standalone, "public"), { recursive: true });
}

const rootEnv = path.resolve(web, "..", ".env");
if (existsSync(rootEnv)) process.loadEnvFile(rootEnv);
process.env.COPILOTKIT_TELEMETRY_DISABLED ??= "true";
process.env.PORT ??= "3100";
process.env.HOSTNAME ??= "127.0.0.1";

const child = spawn(process.execPath, [server], { stdio: "inherit", env: process.env });
for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => child.kill(signal));
}
child.on("exit", (code) => process.exit(code ?? 1));
