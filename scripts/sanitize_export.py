"""sanitize_export.py <n8n export.json> <out.json>: the committed workflow file is this output.

`n8n export:workflow` (n8n 2.49.9) writes a list with one workflow. Instance-made values become
fixed placeholders: version ids, timestamps, the sharing block (project ids and the creator's
user id), an instance id in `meta`, and webhook ids that are not the two invented ones of this
repo. Refused (exit 1, nothing written): an unknown top-level key (a new instance field must be
looked at, not passed through), credential data inside a node, a host path anywhere.
Stdlib only; tests/unit/test_workflow_lint.py checks the committed file holds none of these.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

VERSION_PLACEHOLDER = "sanitized-version-id"
TIME_PLACEHOLDER = "2026-01-01T00:00:00.000Z"
INSTANCE_PLACEHOLDER = "sanitized-instance-id"
WEBHOOK_PLACEHOLDER = "sanitized-webhook-id"
# invented in this repo (not made by an instance), kept so a re-import keeps the same webhook
KNOWN_WEBHOOK_IDS = {"e4c7a1d2-3b5f-4a6e-8d9c-0f1e2a3b4c5d", "a6e0d5f7-1c9b-4d8a-8f2e-7b3c6d5e8fa6"}
KEEP = {
    "active",
    "connections",
    "description",
    "id",
    "isArchived",
    "name",
    "nodeGroups",
    "nodes",
    "pinData",
    "settings",
    "sourceWorkflowId",
    "staticData",
    "tags",
    "triggerCount",
    "versionCounter",
    "versionMetadata",
}
VERSION_KEYS = {"versionId", "activeVersionId"}
TIME_KEYS = {"createdAt", "updatedAt"}
HOST_PATH = re.compile(r"(/home/|/Users/|/root/|/tmp/|/var/|/mnt/|[A-Za-z]:\\)")


class Refused(ValueError):
    pass


def strings(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)
    elif isinstance(value, str):
        yield value


def sanitize_workflow(wf: dict) -> dict:
    out = {}
    for key, value in wf.items():
        if key in KEEP:
            out[key] = value
        elif key in VERSION_KEYS:
            out[key] = VERSION_PLACEHOLDER if value is not None else None
        elif key in TIME_KEYS:
            out[key] = TIME_PLACEHOLDER
        elif key == "shared":
            out[key] = []
        elif key == "meta":
            meta = dict(value or {})
            if "instanceId" in meta:
                meta["instanceId"] = INSTANCE_PLACEHOLDER
            out[key] = meta or None
        else:
            raise Refused(f"unknown top-level key {key!r}: look at it before it is committed")
    nodes = []
    for node in out.get("nodes", []):
        node = dict(node)
        for cred in (node.get("credentials") or {}).values():
            if set(cred) - {"id", "name"}:
                raise Refused(f"node {node.get('name')!r} carries credential data")
        if "webhookId" in node and node["webhookId"] not in KNOWN_WEBHOOK_IDS:
            node["webhookId"] = WEBHOOK_PLACEHOLDER
        nodes.append(node)
    out["nodes"] = nodes
    for text in strings(out):
        if HOST_PATH.search(text):
            raise Refused("a host path is in the export")
    return out


def sanitize(export) -> list:
    workflows = export if isinstance(export, list) else [export]
    return [sanitize_workflow(wf) for wf in workflows]


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: sanitize_export.py <export.json> <out.json>", file=sys.stderr)
        return 2
    try:
        clean = sanitize(json.loads(Path(argv[0]).read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        print(f"sanitize_export: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    Path(argv[1]).write_text(json.dumps(clean, indent=2) + "\n", encoding="utf-8")
    print(f"sanitize_export: {len(clean)} workflow(s) written to {Path(argv[1]).name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
