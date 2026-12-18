"""Read facts from the n8n export: the qualification threshold lives there and nowhere else."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPORT = ROOT / "workflows" / "lead-qualification.json"
THRESHOLD_NODE = "Score at or above threshold"


def load_export(path: Path = EXPORT) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, list):  # `n8n export:workflow` writes a list of workflows
        if len(data) != 1:
            raise ValueError(f"expected one workflow in {path}, found {len(data)}")
        data = data[0]
    return data


def node(workflow: dict, name: str) -> dict:
    for n in workflow["nodes"]:
        if n["name"] == name:
            return n
    raise KeyError(f"no node named {name!r}")


def threshold(workflow: dict) -> int:
    """rightValue of the one `gte` condition on `score` in the threshold IF node."""
    conds = node(workflow, THRESHOLD_NODE)["parameters"]["conditions"]["conditions"]
    if len(conds) != 1:
        raise ValueError("the threshold node must hold exactly one condition")
    cond = conds[0]
    if cond["operator"]["operation"] != "gte" or "score" not in cond["leftValue"]:
        raise ValueError("the threshold condition must be score >= value")
    value = cond["rightValue"]
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError("the threshold must be an integer")
    return value
