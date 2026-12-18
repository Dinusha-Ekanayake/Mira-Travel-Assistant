// Checks or rewrites the catalogue contract fixture shared with the backend.
//
//   npm run contract            exit 1 when the Zod definitions differ from the fixture
//   npm run contract -- --write rewrite the fixture from the Zod definitions
//
// After a deliberate catalogue change, update both definitions.ts and
// backend/app/ui/catalog.py, run with --write, then run the backend contract test
// (uv run pytest tests/unit/test_catalog_contract.py) to confirm Pydantic agrees.
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { CONTRACT_FIXTURE, catalogContract, serialiseContract } from "../tests/support/catalog-contract.ts";

const current = serialiseContract(catalogContract());
const path = fileURLToPath(CONTRACT_FIXTURE);

if (process.argv.includes("--write")) {
  writeFileSync(path, current);
  console.log(`wrote ${path}`);
} else {
  let stored = "";
  try {
    stored = readFileSync(path, "utf8");
  } catch {
    // a missing fixture is reported as a difference below
  }
  if (stored !== current) {
    console.error(`${path} does not match src/mira/catalog/definitions.ts; see scripts/catalog-contract.ts`);
    process.exit(1);
  }
  console.log("catalogue contract fixture is up to date");
}
