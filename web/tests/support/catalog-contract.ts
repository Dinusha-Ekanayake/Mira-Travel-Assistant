// The component catalogue as a plain JSON summary, so the Zod definitions in
// src/mira/catalog/definitions.ts can be compared with the Pydantic models in
// backend/app/ui/catalog.py. backend/tests/unit/test_catalog_contract.py builds the
// same summary from the Pydantic side; both are compared with one committed fixture.
//
// Per component: every prop with its JSON type, whether it is present on every
// payload the backend sends ("required": the backend drops only `None` values, so a
// prop is optional exactly when it may be missing), enum values, array items and
// nested object fields. The A2UI envelope keys `id` and `component` are not props.
// Length, range and pattern limits are not part of the summary.
import { ActionSchema } from "@a2ui/web_core/v0_9";
import { z } from "zod";

import { miraDefinitions } from "../../src/mira/catalog/definitions.ts";

export const CONTRACT_FIXTURE = new URL(
  "../../../backend/tests/fixtures/ui_catalog_contract.json",
  import.meta.url,
);

export type FieldSummary = {
  type: "string" | "integer" | "number" | "boolean" | "array" | "object" | "action";
  required?: boolean;
  enum?: string[];
  items?: FieldSummary;
  fields?: Record<string, FieldSummary>;
};

export type CatalogContract = {
  components: Record<string, { fields: Record<string, FieldSummary> }>;
};

function sortedKeys<T>(record: Record<string, T>): Record<string, T> {
  return Object.fromEntries(Object.keys(record).sort().map((key) => [key, record[key]]));
}

function objectFields(schema: z.ZodObject<z.ZodRawShape>): Record<string, FieldSummary> {
  const fields: Record<string, FieldSummary> = {};
  for (const [name, value] of Object.entries(schema.shape)) {
    const optional = value instanceof z.ZodOptional;
    fields[name] = { required: !optional, ...describe(optional ? value.unwrap() : value) };
  }
  return sortedKeys(fields);
}

function describe(schema: z.ZodTypeAny): FieldSummary {
  if (schema === ActionSchema) return { type: "action" };
  if (schema instanceof z.ZodEffects) return describe(schema.innerType());
  if (schema instanceof z.ZodString) return { type: "string" };
  if (schema instanceof z.ZodNumber) return { type: schema.isInt ? "integer" : "number" };
  if (schema instanceof z.ZodBoolean) return { type: "boolean" };
  if (schema instanceof z.ZodEnum) return { type: "string", enum: [...schema.options].sort() };
  if (schema instanceof z.ZodLiteral) return { type: "string", enum: [String(schema.value)] };
  if (schema instanceof z.ZodArray) return { type: "array", items: describe(schema.element) };
  if (schema instanceof z.ZodObject) return { type: "object", fields: objectFields(schema) };
  throw new Error(`catalog contract: no summary for ${schema._def.typeName}`);
}

/** The summary of `miraDefinitions`, with keys sorted so it serialises stably. */
export function catalogContract(): CatalogContract {
  const components: CatalogContract["components"] = {};
  for (const [name, definition] of Object.entries(miraDefinitions)) {
    components[name] = { fields: objectFields(definition.props) };
  }
  return { components: sortedKeys(components) };
}

/** The summary as the fixture file holds it (two-space JSON, trailing newline). */
export function serialiseContract(contract: CatalogContract): string {
  return `${JSON.stringify(contract, null, 2)}\n`;
}
