"""read_executions.py, check_run.py, the report and the poster, on hand-made inputs."""

from __future__ import annotations

import csv
import http.server
import importlib.util
import json
import sqlite3
import threading

import pytest

from lead_agent import post, report
from tests.helpers import ROOT, gold_rows


def script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


read_executions = script("read_executions")
check_run = script("check_run")


def flatted(value) -> str:
    """A minimal flatted.stringify for the test (objects and strings go to the table)."""
    table: list = []
    nested = dict | list | str

    def put(v):
        if isinstance(v, dict):
            i = len(table)
            table.append(None)
            table[i] = {k: (put(x) if isinstance(x, nested) else x) for k, x in v.items()}
            return str(i)
        if isinstance(v, list):
            i = len(table)
            table.append(None)
            table[i] = [put(x) if isinstance(x, nested) else x for x in v]
            return str(i)
        table.append(v)
        return str(len(table) - 1)

    put(value)
    return json.dumps(table)


def node_run(start: int, *outputs) -> list[dict]:
    return [{"startTime": start, "executionStatus": "success", "data": {"main": list(outputs)}}]


RUN = {
    "resultData": {
        "runData": {
            "Lead webhook": node_run(1, [{"json": {"body": {"email": "a@example.com"}}}]),
            "Qualify lead": node_run(2, [], [{"json": {"error": "x"}}]),
            "Row: needs review": node_run(3, [{"json": {"to": "b@example.org"}}]),
        }
    }
}


def test_unflatten_inverts_flatted():
    assert read_executions.unflatten(flatted(RUN)) == RUN


def test_execution_evidence_keeps_the_path_and_drops_timestamps_and_addresses(tmp_path):
    db = tmp_path / "database.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE execution_entity (id INTEGER, status TEXT, mode TEXT, finished INT)")
    con.execute("CREATE TABLE execution_data (executionId INTEGER, data TEXT)")
    con.execute("INSERT INTO execution_entity VALUES (7, 'success', 'webhook', 1)")
    con.execute("INSERT INTO execution_data VALUES (7, ?)", (flatted(RUN),))
    con.commit()
    out = tmp_path / "executions.json"
    assert read_executions.main([str(db), str(out)]) == 0
    [record] = json.loads(out.read_text())
    assert record["execution"] == 1 and record["qualify_error_output"] is True
    names = [n["node"] for n in record["nodes"]]
    assert names == ["Lead webhook", "Qualify lead", "Row: needs review"]
    assert record["nodes"][1]["items_per_output"] == [0, 1]
    assert "@" not in out.read_text() and "startTime" not in out.read_text()


def fake_run(tmp_path, needs_review_row="needs review"):
    """An out dir as n8n_local.sh leaves it, for L01 (qualified, posted twice) and L05 (error)."""
    out = tmp_path / "out"
    (out / "sheet").mkdir(parents=True)
    (out / "drafts").mkdir()
    (out / "workflow.json").write_text((ROOT / "workflows" / "lead-qualification.json").read_text())
    rows = [
        ["h", "maya.lindqvist@example.com", "B", "qualified", "75", "mid_market", "model", "r"],
        ["", "ops.desk@example.net", "N", needs_review_row, "", "", "", "r"],
    ]
    with (out / "sheet" / "demo-leads__Leads.csv").open("w", newline="") as fh:
        csv.writer(fh).writerows(rows)
    (out / "drafts" / "0001.eml").write_text("To: maya.lindqvist@example.com\nSubject: Re\n\nhi\n")
    lines = [
        {"ref": "L01", "post": 1, "status": 200, "response": {}},
        {"ref": "L05", "post": 1, "status": 200, "response": {}},
        {"ref": "L01", "post": 2, "status": 200, "response": {"duplicate": True}},
    ]
    (out / "responses.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    service = [
        {"ref": "L01", "outcome": "qualified", "reply": {"score": 75, "source": "model"}},
        {"ref": "L05", "outcome": "error"},
        {"ref": "L01", "outcome": "duplicate"},
    ]
    (out / "service.jsonl").write_text("".join(json.dumps(x) + "\n" for x in service))
    respond = {"node": "Respond to webhook"}
    execs = [
        {"status": "success", "nodes": [respond]},
        {"status": "success", "nodes": [respond], "qualify_error_output": True},
        {"status": "success", "nodes": [respond]},
    ]
    (out / "executions.json").write_text(json.dumps(execs))
    return out


def test_check_run_passes_a_correct_run(tmp_path, capsys):
    out = fake_run(tmp_path)
    leads = ROOT / "data" / "leads.jsonl"
    assert check_run.main([str(out), "--leads", str(leads), "--repeat", "L01"]) == 0
    assert "0 failed" in capsys.readouterr().out
    assert json.loads((out / "check.json").read_text())["rows_by_status"] == {
        "needs review": 1,
        "qualified": 1,
    }


def test_check_run_fails_when_the_needs_review_row_is_missing(tmp_path, capsys):
    out = fake_run(tmp_path, needs_review_row="qualified")
    leads = ROOT / "data" / "leads.jsonl"
    assert check_run.main([str(out), "--leads", str(leads), "--repeat", "L01"]) == 1
    assert "FAIL bad sample 2" in capsys.readouterr().out


def test_report_computes_agreement_time_and_cost_from_rows():
    gold = {r["lead"]["ref"]: r["gold"] for r in gold_rows()[:3]}
    records = [
        {
            "ref": "L01",
            "outcome": "qualified",
            "cost_usd": 0.01,
            "reply": {"segment": "mid_market", "score": 75, "source": "model"},
        },
        {
            "ref": "L02",
            "outcome": "qualified",
            "cost_usd": 0.03,
            "reply": {"segment": "mid_market", "score": 50, "source": "model+repair"},
        },
        {"ref": "L03", "outcome": "error"},
    ]
    responses = [
        {"ref": "L01", "post": 1, "elapsed_ms": 100},
        {"ref": "L02", "post": 1, "elapsed_ms": 300},
        {"ref": "L03", "post": 1, "elapsed_ms": 200},
        {"ref": "L01", "post": 2, "elapsed_ms": 5},
    ]
    calls = [{"kind": "qualify"}, {"kind": "qualify"}, {"kind": "repair"}, {"kind": "qualify"}]
    s = report.summarize(gold, records, responses, 60, calls)
    assert s["segment_agreement"] == "1/2" and s["qualified_agreement"] == "1/2"
    assert s["leads_with_error"] == ["L03"] and s["e2e_ms_median"] == 200
    assert s["cost_usd_per_lead"] == 0.02 and s["counted_calls"] == 4 and s["repair_calls"] == 1


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_the_poster_measures_each_post_and_masks_addresses_on_disk(tmp_path, clock):
    class Echo(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Echo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/webhook/lead-intake"
        leads = [r["lead"] for r in gold_rows()[:2]]
        out = tmp_path / "responses.jsonl"
        assert post.post_all(url, leads, out, ["L01"], clock=clock) == 3
    finally:
        server.shutdown()
    rows = [json.loads(x) for x in out.read_text().splitlines()]
    assert [(r["ref"], r["post"], r["status"], r["elapsed_ms"]) for r in rows] == [
        ("L01", 1, 200, 1000),
        ("L02", 1, 200, 1000),
        ("L01", 2, 200, 1000),
    ]
    assert "@" not in out.read_text() and rows[0]["response"]["email"] == "<email>"


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_a_post_that_cannot_connect_is_a_row_with_status_zero_not_a_crash(tmp_path, clock):
    import socket

    with socket.socket() as s:  # a port nobody listens on: bind, read it, close
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    out = tmp_path / "responses.jsonl"
    lead = gold_rows()[0]["lead"]
    n = post.post_all(f"http://127.0.0.1:{port}/webhook/lead-intake", [lead], out, clock=clock)
    [row] = [json.loads(x) for x in out.read_text().splitlines()]
    assert n == 1 and row["status"] == 0 and row["response"] == {"error": "URLError"}
