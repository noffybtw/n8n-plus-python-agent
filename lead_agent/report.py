"""Numbers of a run, computed only from stored rows (docs/LIVE.md names each one).

- segment agreement: answered leads whose stored segment equals the gold segment / answered leads
- qualified agreement: answered leads where (stored score >= the workflow threshold) equals the
  gold `qualified` / answered leads
- leads with an error: their last service row is an error (they are out of both denominators)
- end-to-end time per lead: `elapsed_ms` (webhook in to response out) of the post that produced
  the lead's final service row: its first post in the start that wrote that row, if it was
  answered 200; every post answered otherwise is listed under `failed_posts`, not averaged
- cost per lead: sum of `cost_usd` over the service rows / answered leads (API-equivalent figure
  reported by the CLI, not money paid); counted calls: lines of the counter file
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path

from .providers.base import read_rows
from .providers.budget import of_kind


def read_gold(path: Path) -> dict[str, dict]:
    rows = [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]
    return {row["lead"]["ref"]: row["gold"] for row in rows}


def summarize(
    gold: dict[str, dict],
    records: list[dict] | list[list[dict]],
    responses: list[dict] | list[list[dict]],
    threshold: int,
    calls: list[dict] | None = None,
) -> dict:
    """records and responses: the rows of one start, or one list of rows per start (same order)."""
    starts = list(zip(_per_start(records), _per_start(responses), strict=True))
    last: dict[str, dict] = {}
    final_start: dict[str, int] = {}
    for i, (start_records, _) in enumerate(starts):
        for row in start_records:
            if row.get("outcome") in ("qualified", "error") and row.get("ref") in gold:
                last[row["ref"]] = row
                final_start[row["ref"]] = i
    answered = {r: row for r, row in last.items() if row["outcome"] == "qualified"}
    seg_ok = sum(1 for r, row in answered.items() if row["reply"]["segment"] == gold[r]["segment"])
    qual_ok = sum(
        1
        for r, row in answered.items()
        if (row["reply"]["score"] >= threshold) == gold[r]["qualified"]
    )
    producing = [
        next((x for x in starts[i][1] if x.get("ref") == ref and x.get("post") == 1), None)
        for ref, i in sorted(final_start.items())
    ]
    times = [x["elapsed_ms"] for x in producing if x is not None and x.get("status") == 200]
    failed = [
        {"start": i + 1, "ref": x.get("ref"), "status": x.get("status"), "ms": x["elapsed_ms"]}
        for i, (_, rows) in enumerate(starts)
        for x in rows
        if x.get("status") != 200
    ]
    costs = [
        row["cost_usd"]
        for start_records, _ in starts
        for row in start_records
        if isinstance(row.get("cost_usd"), int | float)
    ]
    n = len(answered)
    return {
        "leads": len(gold),
        "answered": n,
        "leads_with_error": sorted(r for r, row in last.items() if row["outcome"] == "error"),
        "leads_without_service_row": sorted(set(gold) - set(last)),
        "threshold": threshold,
        "segment_agreement": f"{seg_ok}/{n}",
        "qualified_agreement": f"{qual_ok}/{n}",
        "sources": {
            s: sum(1 for row in answered.values() if row["reply"]["source"] == s)
            for s in sorted({row["reply"]["source"] for row in answered.values()})
        },
        "e2e_ms_mean": round(statistics.fmean(times)) if times else None,
        "e2e_ms_median": round(statistics.median(times)) if times else None,
        "e2e_ms_max": max(times) if times else None,
        "e2e_leads": len(times),
        "failed_posts": failed,
        "cost_usd_total": round(sum(costs), 6) if costs else None,
        "cost_usd_per_lead": round(sum(costs) / n, 6) if costs and n else None,
        "counted_calls": len(calls) if calls is not None else None,
        "repair_calls": sum(1 for c in calls or [] if of_kind(c.get("kind", ""), "repair")),
    }


def write_summary(out_dir: Path, summary: dict) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "summary.json"
    path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _per_start(rows: list) -> list[list[dict]]:
    return rows if rows and all(isinstance(x, list) for x in rows) else [rows]


def report(
    leads: Path,
    records: list[Path],
    responses: list[Path],
    threshold: int,
    out_dir: Path,
    calls: Path | None,
) -> dict:
    summary = summarize(
        read_gold(leads),
        [read_rows(p) for p in records],
        [read_rows(p) for p in responses],
        threshold,
        read_rows(calls) if calls is not None else None,
    )
    write_summary(out_dir, summary)
    return summary
