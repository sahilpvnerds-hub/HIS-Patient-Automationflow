"""API contract: what clients (Postman, front-end, mobile apps) depend on.

The contract is extracted from the OpenAPI schema: every operation, its request body and
response codes, and for every schema component its fields, which of them are required, and
the allowed enum values. ``tests/snapshots/api_contract.json`` holds the approved version.

A developer who makes a field required, removes a field or an enum value, or changes an
endpoint without meaning to will see ``tests/api/test_api_contract.py`` fail with a readable
list of changes. An intended change is approved by regenerating the snapshot
(``python scripts/update_api_contract.py``), so the change shows up in the PR diff.
"""

from __future__ import annotations

import json
from pathlib import Path

SNAPSHOT_PATH = Path(__file__).resolve().parent / "snapshots" / "api_contract.json"
HTTP_METHODS = ("get", "post", "put", "patch", "delete")


def build_contract() -> dict:
    from drf_spectacular.generators import SchemaGenerator

    schema = SchemaGenerator().get_schema(request=None, public=True)
    components: dict[str, dict] = {}
    for name, component in sorted(schema["components"]["schemas"].items()):
        if "enum" in component:
            components[name] = {"enum": sorted(str(v) for v in component["enum"] if v)}
        else:
            components[name] = {
                "fields": sorted(component.get("properties", {})),
                "required": sorted(component.get("required", [])),
            }
    operations: dict[str, dict] = {}
    for path, path_item in sorted(schema["paths"].items()):
        for method in HTTP_METHODS:
            operation = path_item.get(method)
            if operation is None:
                continue
            content = operation.get("requestBody", {}).get("content", {})
            ref = next((body["schema"].get("$ref") for body in content.values()), None)
            operations[f"{method.upper()} {path}"] = {
                "request": ref.rsplit("/", 1)[-1] if ref else None,
                "responses": sorted(operation.get("responses", {})),
            }
    return {"components": components, "operations": operations}


def load_snapshot() -> dict:
    return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))


def write_snapshot(contract: dict) -> None:
    SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT_PATH.write_text(
        json.dumps(contract, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )


def describe_changes(approved: dict, current: dict) -> list[str]:
    """Human-readable differences, breaking ones marked so reviewers notice them."""
    changes: list[str] = []
    old_ops, new_ops = approved["operations"], current["operations"]
    for op in sorted(old_ops.keys() - new_ops.keys()):
        changes.append(f"BREAKING  endpoint removed: {op}")
    for op in sorted(new_ops.keys() - old_ops.keys()):
        changes.append(f"added     endpoint: {op}")
    for op in sorted(old_ops.keys() & new_ops.keys()):
        if old_ops[op]["request"] != new_ops[op]["request"]:
            changes.append(
                f"changed   {op}: request body {old_ops[op]['request']} -> "
                f"{new_ops[op]['request']}"
            )
        gone = sorted(set(old_ops[op]["responses"]) - set(new_ops[op]["responses"]))
        added = sorted(set(new_ops[op]["responses"]) - set(old_ops[op]["responses"]))
        if gone:
            changes.append(f"BREAKING  {op}: response codes removed {gone}")
        if added:
            changes.append(f"changed   {op}: response codes added {added}")

    old_comps, new_comps = approved["components"], current["components"]
    for name in sorted(old_comps.keys() - new_comps.keys()):
        changes.append(f"BREAKING  schema removed: {name}")
    for name in sorted(new_comps.keys() - old_comps.keys()):
        changes.append(f"added     schema: {name}")
    for name in sorted(old_comps.keys() & new_comps.keys()):
        old, new = old_comps[name], new_comps[name]
        if "enum" in old or "enum" in new:
            for value in sorted(set(old.get("enum", [])) - set(new.get("enum", []))):
                changes.append(f"BREAKING  {name}: allowed value '{value}' removed")
            for value in sorted(set(new.get("enum", [])) - set(old.get("enum", []))):
                changes.append(f"changed   {name}: allowed value '{value}' added")
            continue
        old_fields, new_fields = set(old["fields"]), set(new["fields"])
        old_req, new_req = set(old["required"]), set(new["required"])
        for field in sorted(old_fields - new_fields):
            changes.append(f"BREAKING  {name}: field '{field}' removed")
        for field in sorted(new_req - old_req):
            how = "new field" if field not in old_fields else "existing field"
            changes.append(
                f"BREAKING  {name}: {how} '{field}' is now REQUIRED "
                "(clients that do not send it get HTTP 400)"
            )
        for field in sorted(new_fields - old_fields - new_req):
            changes.append(f"added     {name}: optional field '{field}'")
        for field in sorted((old_req - new_req) & new_fields):
            changes.append(f"changed   {name}: field '{field}' is no longer required")
    return changes
