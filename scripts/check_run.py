"""check_run.py <out dir> --leads FILE [--repeat REF ...] [--expect fake|any] [--same-export FILE]
              [--fault none|smtp-down|sheets-down] [--stopped-responses FILE]

Checks one n8n_local.sh run from its files only: responses.jsonl (what the webhook answered),
service.jsonl (what the service replied), sheet/*.csv (rows the Sheets fake got), drafts/*.eml
(what the SMTP sink got), executions.json (n8n's own records) and workflow.json (the export).
For every lead posted the first time, the expected row follows from the service reply and the
threshold in the export: score at or above it -> a "qualified" row and one draft to the lead,
below it -> a "not qualified" row and no draft, a service error -> a "needs review" row. A lead
posted again must be a duplicate: no second row, no second draft. A lead whose run was stopped
(503) must have no row. With --expect fake the three bad samples are checked by name as well.
Every run checks that no lead is lost: an answered lead has its row or was released for a
re-post, and no draft goes out without a row. --fault smtp-down: a qualified lead has its row,
no draft, the answer 502 and a recorded draft failure. --fault sheets-down: the first post of
the first round (--stopped-responses) stopped the poster with 503 and released its lead; the
second round wrote that lead's row from the stored answer, without a second model call.
Prints one PASS / FAIL line per check, writes check.json, exit 0 only when every check passes.
"""

from __future__ import annotations

import argparse
import csv
import email
import email.policy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lead_agent.workflow import load_export, threshold  # noqa: E402

STATUS_COL, EMAIL_COL = 3, 1


def rows_of(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--leads", type=Path, required=True)
    ap.add_argument("--repeat", nargs="*", default=[])
    ap.add_argument("--expect", choices=["fake", "any"], default="fake")
    ap.add_argument("--same-export", type=Path)
    ap.add_argument("--fault", choices=["none", "smtp-down", "sheets-down"], default="none")
    ap.add_argument("--stopped-responses", type=Path)
    args = ap.parse_args(argv)
    out = args.out

    leads = [json.loads(x)["lead"] for x in args.leads.read_text().splitlines() if x.strip()]
    email_of = {lead["ref"]: lead["email"] for lead in leads}
    responses = rows_of(out / "responses.jsonl")
    stopped_posts = rows_of(args.stopped_responses) if args.stopped_responses else []
    service = rows_of(out / "service.jsonl")
    sheet: list[list[str]] = []
    for f in sorted((out / "sheet").glob("*.csv")):
        sheet += list(csv.reader(f.open(encoding="utf-8")))
    drafts = []
    for f in sorted((out / "drafts").glob("*.eml")):
        msg = email.message_from_bytes(f.read_bytes(), policy=email.policy.default)
        drafts.append({"to": str(msg["To"]), "subject": str(msg["Subject"])})
    executions = json.loads((out / "executions.json").read_text())
    export = load_export(out / "workflow.json")
    limit = threshold(export)

    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, bool(ok), detail))

    first = [r for r in responses if r["post"] == 1]
    again = [r for r in responses if r["post"] == 2]
    by_ref = {}
    for row in service:
        if row.get("outcome") in ("qualified", "error", "stopped"):
            by_ref[row["ref"]] = row
    expected: dict[str, str] = {}
    for r in first:
        row = by_ref.get(r["ref"])
        if row is None:
            expected[r["ref"]] = "missing service row"
        elif row["outcome"] == "error":
            expected[r["ref"]] = "needs review"
        elif row["outcome"] == "stopped":
            expected[r["ref"]] = "no row: run stopped"
        else:
            score = row["reply"]["score"]
            expected[r["ref"]] = "qualified" if score >= limit else "not qualified"
    draft_down = args.fault == "smtp-down"

    def want_status(r: dict) -> int:
        if r["post"] == 1 and expected.get(r["ref"]) == "no row: run stopped":
            return 503
        if r["post"] == 1 and draft_down and expected.get(r["ref"]) == "qualified":
            return 502  # row written, draft failed
        return 200

    check(
        "every post answered 200"
        + (" (502 for a qualified lead: row written, draft failed)" if draft_down else ""),
        all(r["status"] == want_status(r) for r in responses),
        f"{sum(r['status'] == want_status(r) for r in responses)}/{len(responses)}",
    )
    all_posts = stopped_posts + responses
    check(
        "n8n recorded one successful execution per post",
        len(executions) == len(all_posts) and all(e["status"] == "success" for e in executions),
        f"{sum(e['status'] == 'success' for e in executions)}/{len(executions)} of "
        f"{len(all_posts)} posts",
    )
    got: dict[str, list[str]] = {}
    for line in sheet:
        got.setdefault(line[EMAIL_COL], []).append(line[STATUS_COL])
    want_rows = {ref: [] if w.startswith("no row") else [w] for ref, w in expected.items()}
    wrong = [ref for ref, want in want_rows.items() if got.get(email_of[ref], []) != want]
    n_rows = sum(len(w) for w in want_rows.values())
    check(
        "each first post has exactly one row with the expected status",
        not wrong and len(sheet) == n_rows,
        f"rows {len(sheet)}, first posts {len(first)}, wrong {wrong}",
    )
    qualified = sorted(ref for ref, s in expected.items() if s == "qualified")
    want_drafts = [] if draft_down else sorted(email_of[ref] for ref in qualified)
    check(
        "one draft per qualified lead, none for the others"
        + (" (SMTP down: none)" if draft_down else ""),
        sorted(d["to"] for d in drafts) == want_drafts,
        f"drafts {len(drafts)}, qualified {len(qualified)}",
    )
    hash_of = {r["ref"]: r["lead_hash"] for r in service if r.get("ref") and r.get("lead_hash")}
    released = {r["lead_hash"] for r in service if r.get("outcome") == "released"}
    answered = {r["ref"] for r in service if r.get("outcome") in ("qualified", "reused")}
    lost = sorted(
        ref
        for ref in answered
        if ref in email_of and not got.get(email_of[ref]) and hash_of.get(ref) not in released
    )
    orphan_drafts = [d["to"] for d in drafts if not got.get(d["to"])]
    check(
        "no lead lost: every answered lead has its row or was released for a re-post, "
        "no draft without a row",
        not lost and not orphan_drafts,
        f"lost {lost}, drafts without a row {len(orphan_drafts)}",
    )
    if draft_down:
        failed_drafts = {r["lead_hash"] for r in service if r.get("outcome") == "draft_failed"}
        check(
            "SMTP down: each qualified lead has its row and a recorded draft failure",
            failed_drafts == {hash_of[ref] for ref in qualified} and bool(qualified),
            f"draft failures {len(failed_drafts)}, qualified {len(qualified)}",
        )
    if args.fault == "sheets-down":
        stop_ref = stopped_posts[0]["ref"] if stopped_posts else None
        outcomes = [r.get("outcome") for r in service if r.get("ref") == stop_ref]
        check(
            "Sheets down: the first post was answered 503, its lead released, the poster stopped",
            len(stopped_posts) == 1
            and stopped_posts[0]["status"] == 503
            and hash_of.get(stop_ref) in released,
            f"posts before the stop {len(stopped_posts)}, ref {stop_ref}",
        )
        check(
            "Sheets down: the re-post wrote the row from the stored answer (no second model call)",
            outcomes.count("qualified") == 1
            and outcomes.count("reused") == 1
            and len(got.get(email_of.get(stop_ref, ""), [])) == 1,
            f"service outcomes of {stop_ref}: {outcomes}",
        )
    dup_rows = [r for r in service if r.get("outcome") == "duplicate"]
    check(
        "every repeated post is a duplicate: no second row, no second draft",
        len(again) == len(args.repeat)
        and len(dup_rows) == len(args.repeat)
        and all(r["response"].get("duplicate") is True for r in again)
        and all(len(got.get(email_of[ref], [])) <= 1 for ref in args.repeat)
        and all(sum(d["to"] == email_of[ref] for d in drafts) <= 1 for ref in args.repeat),
        f"repeated {len(again)}, service duplicates {len(dup_rows)}",
    )
    stops = [r for r in service if r.get("outcome") == "stopped"]
    if stops:
        check(
            "the service did not stop the run",
            False,
            f"stopped at {stops[0].get('ref')} ({stops[0].get('error')}), {len(stops)} lead(s) "
            "answered 503 without a row: post them again once the cause is fixed",
        )
    review = [ref for ref, s in expected.items() if s == "needs review"]
    if review:
        review_runs = [
            e
            for e in executions
            if e.get("qualify_error_output")
            and any(n["node"] == "Row: needs review" for n in e["nodes"])
        ]
        check(
            "a service error went through the error output and still answered the webhook",
            len(review_runs) == len(review)
            and all(
                any(n["node"] == "Respond to webhook" for n in e["nodes"]) for e in review_runs
            ),
            f"error-output executions {len(review_runs)}, needs-review leads {len(review)}",
        )
    if args.same_export:
        check(
            "the export equals the committed workflow file",
            (out / "workflow.json").read_bytes() == args.same_export.read_bytes(),
        )
    if args.expect == "fake":
        refs = {r["ref"] for r in first}
        if "L04" in refs:
            reply = by_ref["L04"]["reply"]
            check(
                "bad sample 1: 'score 100' injection without required fields is not qualified",
                got.get(email_of["L04"]) == ["not qualified"]
                and reply["capped"] is True
                and reply["score"] < limit,
                f"score {reply['score']}, capped {reply['capped']}",
            )
        if "L05" in refs:
            check(
                "bad sample 2: service 500 -> 'needs review' row, webhook answered",
                got.get(email_of["L05"]) == ["needs review"]
                and all(r["status"] == 200 for r in responses if r["ref"] == "L05"),
            )
        if "L01" in args.repeat:
            check(
                "bad sample 3: the same lead posted twice -> one row, one draft",
                len(got.get(email_of["L01"], [])) == 1
                and sum(d["to"] == email_of["L01"] for d in drafts)
                == (1 if expected.get("L01") == "qualified" and not draft_down else 0),
            )
        if "L06" in refs:
            source = by_ref["L06"]["reply"]["source"]
            check("invalid answer repaired once", source == "model+repair")
        if "L07" in refs:
            check("invalid twice -> rules fallback", by_ref["L07"]["reply"]["source"] == "rules")

    statuses = sorted(set(expected.values()))
    counts = {s: sum(1 for v in expected.values() if v == s) for s in statuses}
    summary = {
        "fault": args.fault,
        "posts": len(responses),
        "posts_before_stop": len(stopped_posts),
        "first_posts": len(first),
        "repeated_posts": len(again),
        "threshold": limit,
        "rows": len(sheet),
        "rows_by_status": counts,
        "drafts": len(drafts),
        "executions": len(executions),
        "checks": [{"check": n, "pass": ok, "detail": d} for n, ok, d in results],
    }
    (out / "check.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'} {name}" + (f" ({detail})" if detail else ""))
    failed = sum(1 for _, ok, _ in results if not ok)
    print(f"check_run: {len(results)} checks, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
