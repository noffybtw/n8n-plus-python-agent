"""A stop of the run is latched; a lead whose row failed is released and re-posted without a new
model call; a failed draft is recorded and its re-post stays a duplicate."""

from __future__ import annotations

import json
import subprocess

import pytest

from lead_agent.app import create_app
from lead_agent.providers import CallBudget, ClaudeCliProvider, FakeProvider, ProviderDown
from lead_agent.providers.base import read_rows
from tests.helpers import client_for, gold_rows, lead, load_captured

LEADS = [row["lead"] for row in gold_rows()]
ERROR_ENVELOPE = json.dumps(
    {"type": "result", "subtype": "success", "is_error": True, "result": "OAuth session expired"}
)


def cli_app(tmp_path, runner, cap=25):
    budget = CallBudget(tmp_path / "calls.jsonl", cap, max_repairs=5)
    provider = ClaudeCliProvider(budget, timeout_s=10, runner=runner, workdir_factory=lambda: "/x")
    marker = tmp_path / "service-stopped.json"
    app = create_app(
        provider,
        records=tmp_path / "service.jsonl",
        may_repair=lambda _l: budget.used_of_kind("repair") < 5,
        stop_marker=marker,
    )
    return client_for(app), budget, marker


def missing_binary(argv, **kw):
    raise FileNotFoundError(argv[0])


def error_envelope(argv, **kw):
    return subprocess.CompletedProcess(argv, 0, ERROR_ENVELOPE, "")


def empty_exit(argv, **kw):
    return subprocess.CompletedProcess(argv, 1, "", "")


@pytest.mark.parametrize(
    "runner", [error_envelope, missing_binary, empty_exit], ids=["envelope", "binary", "exit"]
)
def test_a_stop_condition_answers_503_and_every_later_lead_at_once_with_no_start(tmp_path, runner):
    client, budget, marker = cli_app(tmp_path, runner)
    replies = [client.post("/qualify", json=one) for one in LEADS]
    assert [r.status_code for r in replies] == [503] * len(LEADS)
    assert replies[0].json() == {"detail": "run stopped: ProviderDown", "stopped": True}
    assert budget.used() == 1  # the start that found the stop; nothing after it
    stop = json.loads(marker.read_text())
    assert stop["reason"] == "ProviderDown" and stop["ref"] == "L01"
    outcomes = [r["outcome"] for r in read_rows(tmp_path / "service.jsonl")]
    assert outcomes == ["stopped"] * len(LEADS)


def test_the_cap_stops_the_run_too(tmp_path):
    answer = '{"score": 66, "segment": "mid_market", "reason": "fits"}'
    env = load_captured("claude-cli-success.synthetic.json")
    env["result"] = answer

    def ok(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, json.dumps(env), "")

    client, budget, marker = cli_app(tmp_path, ok, cap=2)
    codes = [client.post("/qualify", json=one).status_code for one in LEADS[:5]]
    assert codes == [200, 200, 503, 503, 503] and budget.used() == 2
    assert json.loads(marker.read_text())["reason"] == "BudgetExceeded"


def test_a_marker_left_by_an_earlier_process_stops_a_new_service(tmp_path):
    marker = tmp_path / "service-stopped.json"
    marker.write_text('{"reason": "ProviderDown", "ref": "L01", "detail": "x"}\n')
    provider = FakeProvider()
    client = client_for(create_app(provider, stop_marker=marker))
    assert client.post("/qualify", json=lead("L02")).status_code == 503
    assert provider.calls == []


def test_a_stopped_lead_is_tried_again_by_a_new_service(tmp_path):
    def down(system, user, kind):
        raise ProviderDown("cli down")

    from lead_agent.store import LeadStore

    store = LeadStore(tmp_path / "leads.sqlite3")
    first = client_for(create_app(FakeProvider(down), store, stop_marker=tmp_path / "m1"))
    assert first.post("/qualify", json=lead("L02")).status_code == 503
    again = client_for(create_app(FakeProvider(), store, stop_marker=tmp_path / "m2"))
    body = again.post("/qualify", json=lead("L02")).json()
    assert body["duplicate"] is False and body["score"] == 95


def test_a_released_lead_is_answered_from_the_stored_result_without_a_model_call(tmp_path):
    provider = FakeProvider()
    records = tmp_path / "service.jsonl"
    client = client_for(create_app(provider, records=records))
    first = client.post("/qualify", json=lead("L01")).json()
    assert client.post("/release", json={"lead_hash": first["lead_hash"]}).json() == {
        "lead_hash": first["lead_hash"],
        "released": True,
    }
    again = client.post("/qualify", json=lead("L01")).json()
    assert again == first and again["duplicate"] is False
    assert len(provider.calls) == 1  # the stored answer, no second model call
    third = client.post("/qualify", json=lead("L01")).json()
    assert third["duplicate"] is True  # taken once: the row is written now
    outcomes = [r["outcome"] for r in read_rows(records)]
    assert outcomes == ["qualified", "released", "reused", "duplicate"]


def test_a_failed_draft_is_recorded_and_the_re_post_stays_a_duplicate(tmp_path):
    records = tmp_path / "service.jsonl"
    client = client_for(create_app(FakeProvider(), records=records))
    first = client.post("/qualify", json=lead("L01")).json()
    resp = client.post("/draft-failed", json={"lead_hash": first["lead_hash"]})
    assert resp.json() == {"lead_hash": first["lead_hash"], "recorded": True}
    assert client.post("/qualify", json=lead("L01")).json()["duplicate"] is True
    assert [r["outcome"] for r in read_rows(records)] == ["qualified", "draft_failed", "duplicate"]


def test_release_takes_only_a_done_lead_and_a_well_formed_hash():
    client = client_for(create_app(FakeProvider()))
    assert client.post("/release", json={"lead_hash": "a" * 64}).json()["released"] is False
    assert client.post("/release", json={"lead_hash": "not-a-hash"}).status_code == 422
    assert client.post("/draft-failed", json={"lead_hash": "a" * 64, "x": 1}).status_code == 422
