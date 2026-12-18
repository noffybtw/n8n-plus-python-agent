"""The two committed live runs (results/live/run-1 and run-2) and every number quoted from them.

Run 1 was prompt v1 on 7f9f736, run 2 prompt v2 on 098119c; each has its own counter. The tests
read only the committed files: the package's report must reproduce each summary, the files must
hold nothing private, the RESULTS rows, the README and docs/LIVE.md must quote what the files
say, and the sources and the kinds of broken first answers are recounted from the service rows
with the real parser.
"""

from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import sys
from collections import Counter

from lead_agent.qualify import AnswerProblem, parse_answer
from lead_agent.schema import Segment
from tests.helpers import ROOT, gold_rows

LIVE = ROOT / "results" / "live"
RUNS = (1, 2)
HEADS = {1: "7f9f736", 2: "098119c"}
RUN_FILES = (
    "calls.jsonl",
    "summary.json",
    "start-1/service.jsonl",
    "start-1/responses.jsonl",
    "start-1/check.json",
    "start-1/sheet/demo-leads__Leads.csv",
)
CAP = 25
THRESHOLD = 60
PLACEHOLDERS = {"aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeee1", "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeee2"}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
HASH = re.compile(r"\b[0-9a-f]{64}\b")
# built at run time: the literal names must not stand in a committed file
HOST_WORDS = (
    "/home",
    "/Users",
    "/root",
    "/tmp",
    bytes.fromhex("706f6c7961").decode(),
    bytes.fromhex("6f70656e636c6177").decode(),
)
UNIT_USD = "USD, API-equivalent figure reported by the CLI; not money paid"
SECRET_NAMES = {"key", "token", "secret", "password"}
# RESULTS rows: 13 per run, in this order, R12 to R25 for run 1 and the next 13 for run 2
KEYS = (
    "answered",
    "first_valid",
    "model",
    "model+repair",
    "rules",
    "repairs",
    "qualified",
    "segment",
    "calls",
    "cost",
    "per_lead",
    "mean",
    "median",
)
OLD_ROWS = {
    "R1": "169",
    "R2": "4/4",
    "R3": "13/13",
    "R4": "21/21",
    "R5": "20",
    "R6": "11",
    "R7": "1",
    "R8": "218",
    "R9": "10/10",
    "R10": "11/11",
    "R11": "12/12",
}
# where the committed answers differ from the hand labels (LIVE.md names them)
DISAGREE = {
    1: {"qualified": ["L18"], "segment": ["L19"]},
    2: {"qualified": ["L08", "L19"], "segment": ["L14"]},
}
# first answers that broke the format, by what the strict parser says (LIVE.md counts them)
BROKEN = {1: {"object plus text": 4, "ref": 1, "extra": 2}, 2: {"object plus text": 1, "extra": 1}}


def rows_of(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def run_dir(n):
    return LIVE / f"run-{n}"


def summary(n):
    return json.loads((run_dir(n) / "summary.json").read_text(encoding="utf-8"))


def service(n):
    return rows_of(run_dir(n) / "start-1" / "service.jsonl")


def calls(n):
    return rows_of(run_dir(n) / "calls.jsonl")


def last_rows(n):
    gold = {r["lead"]["ref"] for r in gold_rows()}
    last = {}
    for row in service(n):
        if row.get("outcome") in ("qualified", "error") and row.get("ref") in gold:
            last[row["ref"]] = row
    return last


def first_answer_valid(text):
    """Own check of the three-key answer, no pydantic: keys, types, ranges."""
    try:
        o = json.loads(text)
    except ValueError:
        return False
    if not isinstance(o, dict) or set(o) != {"score", "segment", "reason"}:
        return False
    return (
        isinstance(o["score"], int)
        and not isinstance(o["score"], bool)
        and 0 <= o["score"] <= 100
        and o["segment"] in {s.value for s in Segment}
        and isinstance(o["reason"], str)
        and len(o["reason"]) <= 240
    )


def recount(n):
    """Every number of run n from the committed files, with this file's own code."""
    gold = {r["lead"]["ref"]: r["gold"] for r in gold_rows()}
    answered = {k: v for k, v in last_rows(n).items() if v["outcome"] == "qualified"}
    sources = Counter(v["reply"]["source"] for v in answered.values())
    ok_q = sum(
        1 for k, v in answered.items() if (v["reply"]["score"] >= THRESHOLD) == gold[k]["qualified"]
    )
    ok_s = sum(1 for k, v in answered.items() if v["reply"]["segment"] == gold[k]["segment"])
    valid_first = sum(first_answer_valid(v["envelopes"][0]["result"]) for v in answered.values())
    times = [
        r["elapsed_ms"]
        for r in rows_of(run_dir(n) / "start-1" / "responses.jsonl")
        if r.get("post") == 1 and r.get("status") == 200
    ]
    costs = [r["cost_usd"] for r in service(n) if isinstance(r.get("cost_usd"), int | float)]
    cost = round(sum(costs), 6)
    got = len(answered)
    return {
        "answered": f"{got}/{len(gold)}",
        "first_valid": f"{valid_first}/{len(gold)}",
        "model": sources.get("model", 0),
        "model+repair": sources.get("model+repair", 0),
        "rules": sources.get("rules", 0),
        "repairs": f"{sum('repair' in c['kind'] for c in calls(n))}/5",
        "qualified": f"{ok_q}/{got}",
        "segment": f"{ok_s}/{got}",
        "calls": f"{len(calls(n))}/{CAP}",
        "cost": cost,
        "per_lead": round(cost / got, 6),
        "mean": round(statistics.fmean(times)),
        "median": round(statistics.median(times)),
    }


def results_rows():
    out = {}
    for line in (ROOT / "docs" / "RESULTS.md").read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("| R") and re.fullmatch(r"R\d+", cells[0]):
            out[cells[0]] = cells
    return out


def row_id(n, key):
    return f"R{12 + 13 * (n - 1) + KEYS.index(key)}"


def test_the_report_over_the_committed_rows_gives_the_committed_summary(tmp_path):
    """Both runs: `python -m lead_agent report` on the committed service rows, responses and calls
    gives the committed summary.json, field for field and byte for byte. The cost fields are
    compared exactly too: the cost values were shortened to six decimals at import, and the sums
    still round to the same six decimals."""
    for n in RUNS:
        out_dir = tmp_path / f"run-{n}"
        args = [
            sys.executable,
            "-m",
            "lead_agent",
            "report",
            "--records",
            str(run_dir(n) / "start-1" / "service.jsonl"),
            "--responses",
            str(run_dir(n) / "start-1" / "responses.jsonl"),
            "--calls",
            str(run_dir(n) / "calls.jsonl"),
            "--out",
            str(out_dir),
        ]
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        done = subprocess.run(args, capture_output=True, text=True, cwd=ROOT, env=env)
        assert done.returncode == 0, done.stderr
        committed = summary(n)
        fresh = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
        assert fresh == committed, n
        assert json.loads(done.stdout) == committed, n
        assert (out_dir / "summary.json").read_bytes() == (run_dir(n) / "summary.json").read_bytes()


def test_committed_live_files_hold_no_address_no_other_id_no_host_path_and_the_planned_calls():
    files = sorted(p.relative_to(LIVE).as_posix() for p in LIVE.rglob("*") if p.is_file())
    expected = sorted(["run-log.txt"] + [f"run-{n}/{name}" for n in RUNS for name in RUN_FILES])
    assert files == expected
    for rel in files:
        text = (LIVE / rel).read_text(encoding="utf-8")
        for found in EMAIL.findall(text):
            assert found.endswith(("@example.com", "@example.org", "@example.net")), (rel, found)
        assert set(UUID.findall(text)) <= PLACEHOLDERS, rel
        assert not re.search(r"\d{9,}", HASH.sub("<hash>", text)), (rel, "digit run of 9+")
        for word in HOST_WORDS:
            assert word not in text, (rel, word)
        if rel.endswith((".jsonl", ".json")):
            lines = text.splitlines() if rel.endswith(".jsonl") else [text]
            for line in lines:
                assert not names_in(json.loads(line)) & SECRET_NAMES, rel
    for n in RUNS:
        got = calls(n)
        assert [c["n"] for c in got] == list(range(1, len(got) + 1)), n
        assert len(got) == summary(n)["counted_calls"] <= CAP, n
        assert {c["model"] for c in got} == {"claude-sonnet-5-5"}
        assert {c["kind"] for c in got} <= {"qualify", "repair"}
        first = [c["item"] for c in got if c["kind"] == "qualify"]
        assert sorted(first) == [f"L{i:02d}" for i in range(1, 21)], n
        assert sum(c["kind"] == "repair" for c in got) == summary(n)["repair_calls"] <= 5
        check_file = run_dir(n) / "start-1" / "check.json"
        checks = json.loads(check_file.read_text(encoding="utf-8"))["checks"]
        assert checks and all(c["pass"] for c in checks), n
        assert any("export equals the committed workflow file" in c["check"] for c in checks)
        for row in (r for r in service(n) if r["outcome"] == "qualified"):
            assert row["requested_model"] == "claude-sonnet-5-5"
            for env in row["envelopes"]:
                assert env["session_id"] in PLACEHOLDERS and env["uuid"] in PLACEHOLDERS


def names_in(value):
    if isinstance(value, dict):
        inner = [names_in(v) for v in value.values()]
        return {k.lower() for k in value}.union(*inner)
    if isinstance(value, list):
        return set().union(*[names_in(v) for v in value])
    return set()


def test_every_live_number_in_results_readme_and_live_md_equals_the_committed_files():
    rows = results_rows()
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    live = (ROOT / "docs" / "LIVE.md").read_text(encoding="utf-8")
    results = (ROOT / "docs" / "RESULTS.md").read_text(encoding="utf-8")
    want = {n: recount(n) for n in RUNS}
    for rid, value in OLD_ROWS.items():  # the earlier rows are still there, unedited
        assert rows[rid][2] == value and rows[rid][6] == "E1" and rows[rid][7] == "356d75f", rid
    for n in RUNS:
        for key in KEYS:
            rid = row_id(n, key)
            cells = rows[rid]
            assert cells[2] == str(want[n][key]), (rid, cells[2], want[n][key])
            assert (cells[5], cells[6], cells[7]) == ("2026-12-18", "E2", HEADS[n]), rid
            assert cells[8].startswith(f"results/live/run-{n}/"), rid
            assert (ROOT / cells[8]).is_file(), rid
            assert f"live run {n} " in cells[1], rid
            if key in ("cost", "per_lead"):
                assert cells[3] == UNIT_USD, rid
            if key in ("mean", "median"):
                assert cells[3] == "ms", rid
            if key != "model":  # the README quotes it as the first answers valid
                assert f"{want[n][key]} [{rid}]" in readme, (rid, "README")
            near = rf"{re.escape(str(want[n][key]))}\b[^()\n]{{0,40}}\(row {rid}\)"
            assert re.search(near, live), (rid, "LIVE.md")
    assert set(rows) == {f"R{i}" for i in range(1, 39)}
    count = rows["R38"]  # the test count of the import commit, from its raw pytest output
    raw_count = (ROOT / count[8]).read_text(encoding="utf-8")
    passed = re.search(r"(\d+) passed", raw_count)
    assert passed and count[2] == passed.group(1)
    assert count[7] == "f7c557d" and count[6] == "E1"
    assert f"{count[2]} [R38] tests passed on a fresh clone of the live-import" in readme
    assert "169 [R1] on the code commit" in readme
    assert "E2: the two live runs" in results and "Claude Code CLI 2.1.318" in results
    assert "claude-sonnet-5-5` through the subscription (not the paid API)" in results
    assert "real n8n 2.49.9" in results and "Node 24.24.0" in results
    budget = results.split("## Live-call budget", 1)[1]
    assert f"Used: {len(calls(1))} of {CAP} in run 1" in budget
    assert f"{len(calls(2))} of {CAP} in run 2" in budget
    a, b = want[2], want[1]  # the comparison sentence of LIVE.md quotes the same values
    for key in ("first_valid", "repairs", "per_lead", "mean", "qualified", "segment"):
        assert f"{a[key]} against {b[key]}" in live, key
    for phrase in (
        "twenty synthetic leads written for this repo with hand labels",
        "one run per prompt version, one model, no repeat, no spread",
        "is not accuracy on real leads",
        "no better agreement with the hand labels",
        "API-equivalent cost reported by the Claude Code CLI; runs were made under a subscription",
        "not money paid",
        "one run each cannot separate the prompt's effect from the model's run-to-run variation",
    ):
        assert phrase in readme, phrase
    for phrase in (
        "twenty synthetic leads written for this repo, with hand labels",
        "no repeat, no spread",
        "not accuracy on real leads",
        "Agreement with the hand labels did not improve",
        "does not prove that the prompt caused it",
    ):
        assert phrase in live, phrase
    tail = [x for x in readme.splitlines() if "Live files:" in x]
    assert tail and "six decimals" in tail[0]
    assert "fourteen tokens" in tail[0] and "eight tokens" in tail[0]


def test_the_sources_and_the_broken_first_answers_are_recounted_from_the_service_rows():
    for n in RUNS:
        answered = {k: v for k, v in last_rows(n).items() if v["outcome"] == "qualified"}
        assert len(answered) == summary(n)["answered"] == 20, n
        sources, broken = Counter(), Counter()
        for ref, row in answered.items():
            envs = row["envelopes"]
            assert all(e["is_error"] is False and e["subtype"] == "success" for e in envs), ref
            first_ok = first_answer_valid(envs[0]["result"])
            try:
                parse_answer(envs[0]["result"])
                parsed = True
            except AnswerProblem as exc:
                parsed = False
                kind = str(exc).split(":")[0]
                broken["object plus text" if "trailing characters" in str(exc) else kind] += 1
            assert first_ok == parsed, (ref, "own check and the real parser agree")
            if first_ok:
                source = "model"
                assert len(envs) == 1, ref
            elif len(envs) == 2 and first_answer_valid(envs[1]["result"]):
                source = "model+repair"
            else:
                source = "rules"
            assert row["reply"]["source"] == source, (n, ref)
            sources[source] += 1
            assert row["calls"] == len(envs), ref
        assert {k: v for k, v in sources.items() if v} == summary(n)["sources"], n
        assert dict(broken) == BROKEN[n], (n, dict(broken))
        assert sum(broken.values()) == 20 - sources["model"], n
        gold = {r["lead"]["ref"]: r["gold"] for r in gold_rows()}
        found = {
            "qualified": sorted(
                k
                for k, v in answered.items()
                if (v["reply"]["score"] >= THRESHOLD) != gold[k]["qualified"]
            ),
            "segment": sorted(
                k for k, v in answered.items() if v["reply"]["segment"] != gold[k]["segment"]
            ),
        }
        assert found == DISAGREE[n], (n, found)
    live = (ROOT / "docs" / "LIVE.md").read_text(encoding="utf-8")
    for ref in ("L18", "L19", "L08", "L14"):
        assert ref in live, ref
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    assert "seven of the twenty first answers" in live
    assert "seven of the twenty first answers" in decisions
    # the repair calls of run 1 were used up by L18: L19 and L20 had no repair call
    run1 = {c["item"]: c["kind"] for c in calls(1) if c["kind"] == "repair"}
    assert sorted(run1) == ["L03", "L11", "L12", "L14", "L18"]
