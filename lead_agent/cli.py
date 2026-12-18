"""Command line.

python -m lead_agent demo     offline: the service in-process with the fake provider over
                              data/leads.jsonl (no n8n), decisions by the workflow threshold
python -m lead_agent serve    the HTTP service for n8n (fake or claude-cli provider)
python -m lead_agent post     post leads to the n8n webhook and store the responses
python -m lead_agent report   numbers of a run from its stored rows
python -m lead_agent remaining  leads without a stored answer (RESUME of the live run)
python -m lead_agent threshold  print the threshold of the committed workflow export
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import warnings
from pathlib import Path

from . import post, report, workflow
from .providers import OTHER_AUTH, CallBudget, ClaudeCliProvider, FakeProvider
from .providers.base import append_row, read_rows
from .store import LeadStore

DEFAULT_LEADS = workflow.ROOT / "data" / "leads.jsonl"


def build_app(args: argparse.Namespace, runner=subprocess.run):
    from .app import create_app

    may_repair = None
    if args.provider == "claude-cli":
        found = [name for name in OTHER_AUTH if os.environ.get(name)]
        if found:
            raise SystemExit(f"{found[0]} is set: refusing (subscription login only)")
        if args.calls is None:
            raise SystemExit("--calls is required with the claude-cli provider")
        budget = CallBudget(args.calls, args.cap, max_repairs=args.max_repairs)
        provider = ClaudeCliProvider(
            budget, model=args.model, timeout_s=args.cli_timeout, runner=runner
        )

        def may_repair(_lead) -> bool:
            # repair starts of the run so far, a repair's retry included (budget.of_kind)
            return budget.used_of_kind("repair") < args.max_repairs
    else:
        provider = FakeProvider()
    store = LeadStore(args.db) if args.db else LeadStore()
    store.fail_pending()  # a claim a stopped service left pending can be claimed again
    kwargs = {"may_repair": may_repair} if may_repair else {}
    return create_app(provider, store, records=args.records, stop_marker=args.stop_marker, **kwargs)


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    app = build_app(args)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    from fastapi.testclient import TestClient

    from .app import create_app

    threshold = workflow.threshold(workflow.load_export())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    replies = out / "replies.jsonl"
    replies.write_text("", encoding="utf-8")
    leads = post.read_leads(args.leads)
    plan = [(lead, 1) for lead in leads] + [(leads[0], 2)]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        client = TestClient(create_app(FakeProvider()))
    for lead, attempt in plan:
        resp = client.post("/qualify", json=lead)
        body = resp.json()
        if resp.status_code != 200:
            decision = "needs review"
        elif body["duplicate"]:
            decision = "duplicate"
        else:
            decision = "qualified" if body["score"] >= threshold else "not qualified"
        row = {"ref": lead["ref"], "post": attempt, "status": resp.status_code}
        append_row(replies, {**row, "decision": decision, "reply": body})
    rows = read_rows(replies)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["decision"]] = counts.get(row["decision"], 0) + 1
    summary = {"posts": len(rows), "threshold": threshold, "decisions": counts}
    (out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(f"demo: {len(rows)} posts, decisions {json.dumps(counts, sort_keys=True)}")
    print(f"demo output written to {out}")
    return 0


POST_STOPPED = 3  # `post` exit code: the poster stopped after a 503 (README "Run it")


def cmd_post(args: argparse.Namespace) -> int:
    done = post.post_all(args.url, post.read_leads(args.leads), args.out, args.repeat, args.timeout)
    print(f"posted {done.posted} request(s) to the webhook; responses in {args.out}")
    if done.stopped:
        print(f"stopped: {done.stopped}")
        return POST_STOPPED
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    if len(args.records) != len(args.responses):
        raise ValueError("give one --responses file per --records file (one pair per start)")
    threshold = workflow.threshold(workflow.load_export(args.workflow))
    summary = report.report(
        args.leads, args.records, args.responses, threshold, args.out, args.calls
    )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


# the last of these rows of a lead says whether its sheet row is written
WRITTEN = {"qualified", "reused", "draft_failed"}
NOT_WRITTEN = {"error", "stopped", "released"}


def cmd_remaining(args: argparse.Namespace) -> int:
    """Leads whose sheet row is not written according to the service records (RESUME): never
    answered, answered 500 or 503, or answered and then released because the row failed."""
    rows_all = [row for path in args.records for row in read_rows(path)]
    ref_of = {r["lead_hash"]: r["ref"] for r in rows_all if r.get("ref") and r.get("lead_hash")}
    last: dict[str, str] = {}
    for row in rows_all:
        ref = row.get("ref") or ref_of.get(row.get("lead_hash", ""))
        if ref and row.get("outcome") in WRITTEN | NOT_WRITTEN:
            last[ref] = row["outcome"]
    done = {ref for ref, outcome in last.items() if outcome in WRITTEN}
    rows = [x for x in Path(args.leads).read_text(encoding="utf-8").splitlines() if x.strip()]
    left = [x for x in rows if json.loads(x)["lead"]["ref"] not in done]
    Path(args.out).write_text("".join(x + "\n" for x in left), encoding="utf-8")
    print(f"{len(left)} of {len(rows)} lead(s) without a written row written to {args.out}")
    return 0


def cmd_threshold(args: argparse.Namespace) -> int:
    print(workflow.threshold(workflow.load_export(args.workflow)))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lead_agent")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("demo", help="offline: the service in-process with the fake provider")
    p.add_argument("--leads", type=Path, default=DEFAULT_LEADS)
    p.add_argument("--out", type=Path, default=Path("results/tmp/demo"))
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("serve", help="HTTP service for n8n")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--provider", choices=["fake", "claude-cli"], default="fake")
    p.add_argument("--db", type=Path, help="SQLite file for lead_hash (default: in memory)")
    p.add_argument("--records", type=Path, help="append one scrubbed row per /qualify call")
    p.add_argument("--calls", type=Path, help="counter file of the claude-cli provider")
    p.add_argument("--cap", type=int, default=0, help="counted CLI starts allowed (max 25)")
    p.add_argument("--max-repairs", type=int, default=0, help="repair calls allowed in the run")
    p.add_argument("--model", default="claude-sonnet-5-5")
    p.add_argument(
        "--cli-timeout",
        type=float,
        default=120.0,
        help="seconds per CLI start at most; all starts of a lead share one deadline (qualify.py)",
    )
    p.add_argument("--stop-marker", type=Path, help="file written when the run is stopped")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("post", help="post leads to the n8n webhook")
    p.add_argument("--url", required=True)
    p.add_argument("--leads", type=Path, default=DEFAULT_LEADS)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--repeat", action="append", default=[], help="ref to post a second time")
    p.add_argument("--timeout", type=float, default=330.0)
    p.set_defaults(func=cmd_post)

    p = sub.add_parser("report", help="numbers of a run from its stored rows")
    p.add_argument("--leads", type=Path, default=DEFAULT_LEADS)
    p.add_argument("--records", type=Path, nargs="+", required=True, help="one file per start")
    p.add_argument("--responses", type=Path, nargs="+", required=True, help="same starts, order")
    p.add_argument("--calls", type=Path)
    p.add_argument("--workflow", type=Path, default=workflow.EXPORT)
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("remaining", help="leads without a stored answer (RESUME)")
    p.add_argument("--leads", type=Path, default=DEFAULT_LEADS)
    p.add_argument("--records", type=Path, nargs="*", default=[])
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(func=cmd_remaining)

    p = sub.add_parser("threshold", help="threshold of the workflow export")
    p.add_argument("--workflow", type=Path, default=workflow.EXPORT)
    p.set_defaults(func=cmd_threshold)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (OSError, ValueError, KeyError) as exc:
        print(f"lead_agent {args.command}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
