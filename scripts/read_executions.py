"""read_executions.py <n8n database.sqlite> <out.json>: sanitized evidence of every execution.

n8n 2.49.9 keeps executions in its SQLite file: `execution_entity` (id, status, mode, finished, ...)
and `execution_data` (`data` = the run data serialized with the `flatted` format: a JSON array
whose first element is the root and whose string values inside objects and arrays are indexes
into that array). Read without the n8n UI or REST API and without a login.

Kept per execution: its order number, status, mode, finished flag, the nodes that ran in run
order with their status and the item count of each output, and the reply of "Qualify lead"
(output 0) or the fact that its error output fired. Left out: timestamps, ids, headers, the
lead itself; e-mail addresses are masked in what is kept.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path

EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
REPLY_KEYS = ("duplicate", "score", "segment", "source", "capped", "missing_fields", "repair_calls")


def unflatten(text: str):
    """Inverse of flatted.stringify for JSON-only values."""
    table = json.loads(text)
    done: dict[int, object] = {}

    def resolve(i: int):
        if i in done:
            return done[i]
        v = table[i]
        if isinstance(v, dict):
            obj: dict = {}
            done[i] = obj
            for k, x in v.items():
                obj[k] = resolve(int(x)) if isinstance(x, str) else x
            return obj
        if isinstance(v, list):
            arr: list = []
            done[i] = arr
            arr.extend(resolve(int(x)) if isinstance(x, str) else x for x in v)
            return arr
        return v

    return resolve(0)


def mask(value):
    if isinstance(value, dict):
        return {k: mask(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask(v) for v in value]
    if isinstance(value, str):
        return EMAIL.sub("<email>", value)
    return value


def summarize(n: int, status: str, mode: str, finished, data: dict) -> dict:
    run_data = data.get("resultData", {}).get("runData", {})
    runs = []
    for name, node_runs in run_data.items():
        for run in node_runs:
            outputs = (run.get("data") or {}).get("main") or []
            runs.append(
                (
                    run.get("startTime") or 0,
                    run.get("executionIndex", 0),
                    {
                        "node": name,
                        "status": run.get("executionStatus"),
                        "items_per_output": [len(o or []) for o in outputs],
                    },
                )
            )
    runs.sort(key=lambda r: (r[0], r[1]))
    record = {
        "execution": n,
        "status": status,
        "mode": mode,
        "finished": bool(finished),
        "nodes": [r[2] for r in runs],
    }
    qualify = run_data.get("Qualify lead")
    if qualify:
        outputs = (qualify[0].get("data") or {}).get("main") or []
        if outputs and outputs[0]:
            body = outputs[0][0].get("json", {})
            record["qualify_reply"] = {k: body.get(k) for k in REPLY_KEYS}
        if len(outputs) > 1 and outputs[1]:
            record["qualify_error_output"] = True
    return mask(record)


def read(db_path: Path) -> list[dict]:
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    rows = db.execute(
        "SELECT e.id, e.status, e.mode, e.finished, d.data FROM execution_entity e "
        "JOIN execution_data d ON d.executionId = e.id ORDER BY e.id"
    ).fetchall()
    return [
        summarize(n, status, mode, finished, unflatten(data))
        for n, (_id, status, mode, finished, data) in enumerate(rows, 1)
    ]


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: read_executions.py <database.sqlite> <out.json>", file=sys.stderr)
        return 2
    try:
        records = read(Path(argv[0]))
    except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
        print(f"read_executions: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    Path(argv[1]).write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    print(f"read_executions: {len(records)} execution(s) written to {Path(argv[1]).name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
