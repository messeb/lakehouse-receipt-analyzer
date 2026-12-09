"""Pick workspace-specific defaults for the bundle from the Databricks CLI's JSON output.

Workspaces differ: Free Edition and workspaces created with Unity Catalog enabled have a
`workspace` catalog, older ones `main`; the Foundation Model endpoints on offer differ by edition
and region. The Makefile pipes the CLI output in and passes the result as a bundle variable.

    databricks catalogs list --output json          | python3 databricks/detect.py catalog
    databricks serving-endpoints list --output json | python3 databricks/detect.py serving-endpoint
    databricks bundle summary -t dev --output json  | python3 databricks/detect.py deployed-schema

Prints the name, or nothing (exit code 1) if none fits. Standard library only: the Makefile runs it
with the system python.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable

# --- catalog -------------------------------------------------------------------------------------

PREFERRED_CATALOGS = ("workspace", "main")
SKIP_CATALOGS = {"system", "samples", "hive_metastore", "__databricks_internal"}
SKIP_CATALOG_TYPES = {"SYSTEM_CATALOG", "DELTASHARING_CATALOG", "FOREIGN_CATALOG", "INTERNAL_CATALOG"}


def pick_catalog(payload: object) -> str | None:
    """`workspace`, then `main`, then the first other catalog that can hold a schema."""
    usable = [
        c["name"]
        for c in _items(payload, "catalogs")
        if c["name"] not in SKIP_CATALOGS and c.get("catalog_type") not in SKIP_CATALOG_TYPES
    ]
    for name in PREFERRED_CATALOGS:
        if name in usable:
            return name
    return usable[0] if usable else None


# --- serving endpoint ----------------------------------------------------------------------------

# Vision-capable chat models, best first for receipt extraction. Within a family the highest version
# wins, e.g. databricks-claude-sonnet-4-5 over databricks-claude-sonnet-4.
VISION_FAMILIES = (
    r"claude.*sonnet|sonnet.*claude",
    r"gpt-5(?!.*nano)",
    r"gemini",
    r"claude.*haiku",
    r"claude.*opus",
    r"llama-4-maverick",
    r"gemma-3",
)


def pick_serving_endpoint(payload: object) -> str | None:
    """The best ready, vision-capable chat endpoint (see VISION_FAMILIES)."""
    names = [
        e["name"]
        for e in _items(payload, "endpoints")
        if (e.get("state") or {}).get("ready", "READY") == "READY" and "embedding" not in str(e.get("task", ""))
    ]
    for family in VISION_FAMILIES:
        matches = [n for n in names if re.search(family, n.lower())]
        if matches:
            return max(matches, key=_version)
    return None


def _version(name: str) -> tuple[int, ...]:
    return tuple(int(d) for d in re.findall(r"\d+", name))


# --- deployed schema -----------------------------------------------------------------------------


def pick_deployed_schema(payload: object) -> str | None:
    """Full name of the schema this bundle deployed (`bundle summary`), e.g. workspace.dev_jana_receipts.

    Only resources with an `id` exist in the workspace; in development mode the name carries the
    dev_<user>_ prefix, so it is read from the deployment, not rebuilt from the variables.
    """
    resources = payload.get("resources") if isinstance(payload, dict) else None
    schemas = resources.get("schemas") if isinstance(resources, dict) else None
    schema = schemas.get("receipts") if isinstance(schemas, dict) else None
    full_name = schema.get("id") if isinstance(schema, dict) else None
    return full_name if isinstance(full_name, str) and full_name.count(".") == 1 else None


# --- shared --------------------------------------------------------------------------------------


def _items(payload: object, key: str) -> list[dict[str, object]]:
    items = payload.get(key, []) if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return []
    return [i for i in items if isinstance(i, dict) and isinstance(i.get("name"), str)]


PICKERS: dict[str, Callable[[object], str | None]] = {
    "catalog": pick_catalog,
    "serving-endpoint": pick_serving_endpoint,
    "deployed-schema": pick_deployed_schema,
}


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in PICKERS:
        print(f"usage: detect.py {{{'|'.join(PICKERS)}}} < cli-output.json", file=sys.stderr)
        return 2
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 1
    name = PICKERS[argv[0]](payload)
    if name:
        print(name)
    return 0 if name else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
