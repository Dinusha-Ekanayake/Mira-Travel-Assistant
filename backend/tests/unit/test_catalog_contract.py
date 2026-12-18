"""The Pydantic UI catalogue and the browser's Zod mirror describe the same contract.

``tests/fixtures/ui_catalog_contract.json`` summarises the catalogue: per component,
each prop's JSON type, whether it is on every payload, enum values, array items and
nested fields. The web side writes it from ``web/src/mira/catalog/definitions.ts``
(``npm run contract -- --write`` in ``web/``) and its own test checks it; this test
builds the same summary from the Pydantic models. If either side changes alone, one of
the two tests fails.

"required" here means present on every payload the backend sends. Components are
dumped with ``exclude_none=True``, so a prop is optional exactly when it may be
``None``; a prop with a non-``None`` default is always sent. The A2UI envelope keys
``id`` and ``component`` are not props. Length, range and pattern limits are not
compared.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, get_args

from pydantic import BaseModel

from app.ui.catalog import COMPONENT_NAMES, AnyComponent

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "ui_catalog_contract.json"
ENVELOPE_KEYS = {"id", "component"}
# The Action model maps to the A2UI action schema on the web side; its event names are
# checked by the backend's own tests, not by this summary.
OPAQUE_REFS = {"Action": {"type": "action"}}
REFRESH = (
    "The UI catalogue no longer matches tests/fixtures/ui_catalog_contract.json. Update "
    "web/src/mira/catalog/definitions.ts to match backend/app/ui/catalog.py, then run "
    "`npm run contract -- --write` in web/ to refresh the fixture."
)


def _resolve(schema: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    ref = schema.get("$ref")
    if ref is None:
        return schema
    name = ref.rsplit("/", 1)[-1]
    if name in OPAQUE_REFS:
        return {"$opaque": name}
    return dict(defs[name])


def _describe(schema: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    schema = _resolve(schema, defs)
    if "$opaque" in schema:
        return dict(OPAQUE_REFS[schema["$opaque"]])
    if "enum" in schema or "const" in schema:
        values = schema.get("enum", [schema.get("const")])
        return {"type": "string", "enum": sorted(str(v) for v in values)}
    kind = schema.get("type")
    if kind in {"string", "integer", "number", "boolean"}:
        return {"type": kind}
    if kind == "array":
        return {"type": "array", "items": _describe(schema["items"], defs)}
    if kind == "object" and "properties" in schema:
        return {"type": "object", "fields": _fields(schema, defs, envelope=False)}
    raise AssertionError(f"no contract summary for schema {schema!r}")


def _field(schema: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    variants = schema.get("anyOf")
    if variants is not None:
        present = [v for v in variants if v.get("type") != "null"]
        assert len(present) == 1, f"unsupported union {schema!r}"
        return {"required": len(present) == len(variants), **_describe(present[0], defs)}
    return {"required": True, **_describe(schema, defs)}


def _fields(schema: dict[str, Any], defs: dict[str, Any], *, envelope: bool) -> dict[str, Any]:
    props = schema["properties"]
    return {
        name: _field(props[name], defs)
        for name in sorted(props)
        if not (envelope and name in ENVELOPE_KEYS)
    }


def _component_summary(model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema(by_alias=True, mode="serialization")
    return {"fields": _fields(schema, schema.get("$defs", {}), envelope=True)}


def catalog_contract() -> dict[str, Any]:
    models: tuple[type[BaseModel], ...] = get_args(AnyComponent)
    components = {
        model.model_fields["component"].default: _component_summary(model) for model in models
    }
    return {"components": dict(sorted(components.items()))}


def test_every_catalogue_component_is_summarised() -> None:
    assert set(catalog_contract()["components"]) == COMPONENT_NAMES


def test_pydantic_catalogue_matches_the_web_contract_fixture() -> None:
    expected = json.loads(FIXTURE.read_text(encoding="utf-8"))
    actual = catalog_contract()
    if actual != expected:
        lines = [REFRESH]
        names = sorted(set(actual["components"]) | set(expected["components"]))
        for name in names:
            ours = actual["components"].get(name)
            theirs = expected["components"].get(name)
            if ours is None or theirs is None:
                side = "backend" if theirs is None else "fixture"
                lines.append(f"{name}: only in the {side}")
                continue
            for field in sorted(set(ours["fields"]) | set(theirs["fields"])):
                a, b = ours["fields"].get(field), theirs["fields"].get(field)
                if a != b:
                    lines.append(f"{name}.{field}: backend={json.dumps(a)} fixture={json.dumps(b)}")
        raise AssertionError("\n".join(lines))
