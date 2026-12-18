"""workflow_mermaid.py [export.json]: the README diagram, generated from the n8n export.

Prints a mermaid flowchart: one box per node in export order (IF nodes as diamonds with their
condition), one arrow per connection, IF outputs labelled true / false and an error output
labelled error. tests/unit/test_workflow_lint.py compares it with the mermaid block of README.md,
so the diagram cannot drift from the committed workflow. Stdlib only.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[1] / "workflows" / "lead-qualification.json"
KIND = {
    "n8n-nodes-base.webhook": "Webhook",
    "n8n-nodes-base.httpRequest": "HTTP Request",
    "n8n-nodes-base.if": "IF",
    "n8n-nodes-base.emailSend": "Send Email",
    "n8n-nodes-base.respondToWebhook": "Respond to Webhook",
}
OPS = {"gte": ">=", "gt": ">", "lte": "<=", "lt": "<", "equals": "=", "true": "is true"}
ENV = re.compile(r"\$env\.([A-Z_]+)")


def field(expr: str) -> str:
    m = re.search(r"\$json\.([a-z_]+)", expr)
    named = re.search(r"\.includes\('([^']+)'\)", expr)
    if m and named:
        return f"{m.group(1)} names '{named.group(1)}'"
    return m.group(1) if m else expr


def label(node: dict) -> str:
    kind = KIND.get(node["type"], node["type"])
    p = node.get("parameters", {})
    if kind == "IF":
        c = p["conditions"]["conditions"][0]
        op = OPS.get(c["operator"]["operation"], c["operator"]["operation"])
        right = "" if c["operator"].get("singleValue") else f" {c['rightValue']}"
        return f"{node['name']}: {field(c['leftValue'])} {op}{right}"
    if kind == "HTTP Request":
        url = p.get("url", "")
        env = ENV.findall(url)
        tail = url.split("?", 1)[0].rsplit("/", 1)[-1]
        return f"{node['name']} ({kind} to {env[0] if env else 'a fixed URL'} {tail})"
    if kind == "Webhook":
        return f"{node['name']} ({kind} {p.get('httpMethod', 'GET')} /{p.get('path', '')})"
    if kind == "Respond to Webhook":
        return f"{node['name']} ({kind}, {p.get('options', {}).get('responseCode', 200)})"
    return f"{node['name']} ({kind})"


def mermaid(workflow: dict) -> str:
    ids = {n["name"]: f"N{i}" for i, n in enumerate(workflow["nodes"], 1)}
    lines = ["flowchart LR"]
    for n in workflow["nodes"]:
        text = label(n).replace('"', "'")
        shape = ('{"', '"}') if n["type"] == "n8n-nodes-base.if" else ('["', '"]')
        lines.append(f"  {ids[n['name']]}{shape[0]}{text}{shape[1]}")
    by_name = {n["name"]: n for n in workflow["nodes"]}
    for src in workflow["nodes"]:
        outputs = workflow["connections"].get(src["name"], {}).get("main", [])
        for idx, targets in enumerate(outputs):
            if src["type"] == "n8n-nodes-base.if":
                tag = ["true", "false"][idx]
            elif src.get("onError") == "continueErrorOutput" and idx == len(outputs) - 1:
                tag = "error"
            else:
                tag = ""
            arrow = f" -->|{tag}| " if tag else " --> "
            for t in targets or []:
                if t["node"] in by_name:
                    lines.append(f"  {ids[src['name']]}{arrow}{ids[t['node']]}")
    return "\n".join(lines) + "\n"


def load(path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data[0] if isinstance(data, list) else data


if __name__ == "__main__":
    sys.stdout.write(mermaid(load(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT)))
