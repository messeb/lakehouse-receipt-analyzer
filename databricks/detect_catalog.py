"""Pick the Unity Catalog catalog for the bundle from `databricks catalogs list --output json`.

Free Edition and workspaces created with Unity Catalog enabled have a `workspace` catalog; older
workspaces usually have `main`. Prefers `workspace`, then `main`, then the first other catalog
that can hold a schema. Reads the CLI's JSON on stdin and prints the name (nothing if none fits).

    databricks catalogs list --output json | python3 databricks/detect_catalog.py

Standard library only: the Makefile runs it with the system python before uv is involved.
"""

from __future__ import annotations

import json
import sys

PREFERRED = ("workspace", "main")
SKIP = {"system", "samples", "hive_metastore", "__databricks_internal"}
SKIP_TYPES = {"SYSTEM_CATALOG", "DELTASHARING_CATALOG", "FOREIGN_CATALOG", "INTERNAL_CATALOG"}


def pick(payload: object) -> str | None:
    items = payload.get("catalogs", []) if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return None
    usable = [
        c["name"]
        for c in items
        if isinstance(c, dict)
        and isinstance(c.get("name"), str)
        and c["name"] not in SKIP
        and c.get("catalog_type") not in SKIP_TYPES
    ]
    for name in PREFERRED:
        if name in usable:
            return name
    return usable[0] if usable else None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 1
    name = pick(payload)
    if name:
        print(name)
    return 0 if name else 1


if __name__ == "__main__":
    raise SystemExit(main())
