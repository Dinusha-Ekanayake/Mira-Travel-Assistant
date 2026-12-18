import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { miraDefinitions } from "../src/mira/catalog/definitions.ts";
import { CONTRACT_FIXTURE, catalogContract, serialiseContract } from "./support/catalog-contract.ts";

// backend/tests/unit/test_catalog_contract.py compares the Pydantic catalogue with the
// same fixture. Refresh it with `npm run contract -- --write` after a deliberate change.
test("the Zod catalogue matches the shared contract fixture", () => {
  const fixture = JSON.parse(readFileSync(CONTRACT_FIXTURE, "utf8"));
  assert.deepEqual(
    catalogContract(),
    fixture,
    "definitions.ts and the fixture differ: update the backend too, then `npm run contract -- --write`",
  );
});

test("the fixture file is in its canonical form", () => {
  assert.equal(readFileSync(CONTRACT_FIXTURE, "utf8"), serialiseContract(catalogContract()));
});

test("every catalogue component is summarised, without envelope keys", () => {
  const { components } = catalogContract();
  assert.deepEqual(Object.keys(components), Object.keys(miraDefinitions).sort());
  for (const [name, { fields }] of Object.entries(components)) {
    assert.ok(!("id" in fields) && !("component" in fields), name);
  }
});

test("optional props and enums are recorded", () => {
  const { fields } = catalogContract().components.TourCard;
  assert.deepEqual(fields.category, { required: false, type: "string" });
  assert.deepEqual(fields.accent, {
    required: true,
    type: "string",
    enum: ["coral", "leaf", "sky", "sun", "teal"],
  });
  assert.deepEqual(fields.action, { required: false, type: "action" });
});
