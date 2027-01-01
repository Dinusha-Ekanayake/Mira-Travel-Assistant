import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { describe, test } from "node:test";
import { fileURLToPath } from "node:url";

const web = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const require = createRequire(path.join(web, "package.json"));

function manifest(file: string): { version?: string; dependencies?: Record<string, string> } {
  return JSON.parse(readFileSync(file, "utf8"));
}

describe("pinned packages", () => {
  test("the AG-UI client is the version CopilotKit is built against", () => {
    // Two copies of @ag-ui/client make HttpAgent and CopilotKit's AbstractAgent different
    // types, so the runtime route stops compiling. Dependabot leaves this pin alone.
    const ours = manifest(path.join(web, "package.json")).dependencies?.["@ag-ui/client"];
    const shared = require.resolve("@copilotkit/shared/package.json");
    const theirs = manifest(shared).dependencies?.["@ag-ui/client"];
    assert.ok(ours, "web/package.json should pin @ag-ui/client");
    assert.ok(theirs, "@copilotkit/shared should depend on @ag-ui/client");
    assert.equal(ours, theirs.replace(/^[\^~]/, ""));
  });
});
