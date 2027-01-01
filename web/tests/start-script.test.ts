import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { describe, test } from "node:test";
import { fileURLToPath } from "node:url";

const web = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

describe("npm start", () => {
  test("serves the standalone build, since next start does not support it", () => {
    const scripts = JSON.parse(readFileSync(path.join(web, "package.json"), "utf8")).scripts;
    const config = readFileSync(path.join(web, "next.config.ts"), "utf8");
    assert.match(config, /output:\s*"standalone"/);
    assert.equal(scripts.start, "node scripts/start.mjs");
    assert.doesNotMatch(scripts.start, /next start/);
  });

  test("explains what to do when there is no build yet", () => {
    const fake = mkdtempSync(path.join(tmpdir(), "mira-start-"));
    try {
      mkdirSync(path.join(fake, "web", "scripts"), { recursive: true });
      const script = path.join(fake, "web", "scripts", "start.mjs");
      copyFileSync(path.join(web, "scripts", "start.mjs"), script);
      const run = spawnSync(process.execPath, [script], { encoding: "utf8" });
      assert.equal(run.status, 1);
      assert.match(run.stderr, /npm run build/);
    } finally {
      rmSync(fake, { recursive: true, force: true });
    }
  });
});
