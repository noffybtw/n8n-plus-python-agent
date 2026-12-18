"""One deadline per lead keeps every start of it inside the workflow's node timeout; a repair's
retry counts as a repair, so at most MAX_REPAIRS repair starts happen in a run."""

from __future__ import annotations

import argparse
import itertools
import json
import subprocess

import pytest

from lead_agent import qualify
from lead_agent.app import create_app
from lead_agent.cli import build_app
from lead_agent.providers import (
    CallBudget,
    ClaudeCliProvider,
    Deadline,
    DeadlineExceeded,
    RepairLimitReached,
)
from lead_agent.workflow import load_export, node
from tests.helpers import client_for, lead, load_captured

NODE_TIMEOUT_S = node(load_export(), "Qualify lead")["parameters"]["options"]["timeout"] / 1000
CLI_TIMEOUT_S = 120.0  # serve --cli-timeout default


def envelope(text: str) -> str:
    env = load_captured("claude-cli-success.synthetic.json")
    env["result"] = text
    return json.dumps(env)


class Scripted:
    """An injected runner: each step is "timeout", "notjson" or "ok"; records every timeout."""

    def __init__(self, steps):
        self.steps = iter(steps)
        self.timeouts: list[float] = []

    def __call__(self, argv, **kw):
        self.timeouts.append(kw["timeout"])
        step = next(self.steps)
        if step == "timeout":
            raise subprocess.TimeoutExpired(argv, kw["timeout"])
        text = (
            "not json"
            if step == "notjson"
            else '{"score": 70, "segment": "partner", "reason": "ok"}'
        )
        return subprocess.CompletedProcess(argv, 0, envelope(text), "")


def worst_case(tmp_path, steps):
    run = Scripted(steps)
    budget = CallBudget(tmp_path / "calls.jsonl", 25)
    p = ClaudeCliProvider(budget, timeout_s=CLI_TIMEOUT_S, runner=run, workdir_factory=lambda: "/x")
    resp = client_for(create_app(p)).post("/qualify", json=lead("L01"))
    return run, budget, resp


@pytest.mark.parametrize(
    "steps",
    [
        ["timeout", "notjson", "timeout", "ok"],  # the review's repro B
        itertools.repeat("timeout"),
        itertools.cycle(["notjson"]),
        ["notjson", "timeout", "timeout", "ok"],
    ],
    ids=["repro-B", "all-timeouts", "all-invalid", "repair-times-out"],
)
def test_all_starts_of_one_lead_fit_inside_the_node_timeout_read_from_the_export(tmp_path, steps):
    run, budget, resp = worst_case(tmp_path, steps)
    # every start may run its whole timeout: their sum is the worst case of this lead
    assert sum(run.timeouts) <= qualify.DEADLINE_S < NODE_TIMEOUT_S
    assert len(run.timeouts) == budget.used()
    assert resp.status_code in (200, 500)


def test_after_the_deadline_the_lead_is_a_500_not_a_late_answer(tmp_path):
    run, budget, resp = worst_case(tmp_path, ["timeout", "notjson", "timeout", "ok"])
    assert resp.status_code == 500
    assert resp.json() == {"detail": "qualification failed: DeadlineExceeded"}
    kinds = [json.loads(x)["kind"] for x in (tmp_path / "calls.jsonl").read_text().splitlines()]
    assert kinds == ["qualify", "retry:qualify"]  # the repair could not finish in time: not started


def test_a_deadline_never_grants_past_its_end_and_refuses_a_start_too_short_to_finish():
    now = [0.0]
    d = Deadline(270, clock=lambda: now[0])
    assert [d.grant(200), d.grant(120)] == [200, 70]  # the second ends at the deadline
    with pytest.raises(DeadlineExceeded):
        d.grant(120)
    late = Deadline(270, clock=lambda: now[0])
    now[0] = 230.0  # 40 s left: less than a useful start
    with pytest.raises(DeadlineExceeded):
        late.grant(120)


def serve_args(tmp_path, max_repairs=5):
    return argparse.Namespace(
        provider="claude-cli",
        calls=tmp_path / "calls.jsonl",
        cap=25,
        max_repairs=max_repairs,
        model="claude-sonnet-5-5",
        cli_timeout=CLI_TIMEOUT_S,
        db=None,
        records=None,
        stop_marker=None,
    )


def prefill(tmp_path, kinds):
    lines = [
        {"n": i + 1, "kind": k, "model": "m", "item": "x", "ts": "t"} for i, k in enumerate(kinds)
    ]
    (tmp_path / "calls.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))


def test_serve_makes_no_sixth_repair_start_when_retries_of_repairs_used_the_five(tmp_path):
    prefill(tmp_path, ["qualify", "repair", "retry:repair", "repair", "retry:repair", "repair"])
    run = Scripted(["notjson", "ok", "ok"])
    body = (
        client_for(build_app(serve_args(tmp_path), runner=run))
        .post("/qualify", json=lead("L01"))
        .json()
    )
    assert len(run.timeouts) == 1  # the first call only
    assert body["source"] == "rules" and body["repair_calls"] == 0


def test_serve_makes_the_fifth_repair_start(tmp_path):
    prefill(tmp_path, ["qualify", "repair", "retry:repair", "repair", "retry:repair"])
    run = Scripted(["notjson", "ok"])
    body = (
        client_for(build_app(serve_args(tmp_path), runner=run))
        .post("/qualify", json=lead("L01"))
        .json()
    )
    assert len(run.timeouts) == 2 and body["source"] == "model+repair"


def test_the_retry_of_the_fifth_repair_is_refused_by_the_counter(tmp_path):
    budget = CallBudget(tmp_path / "calls.jsonl", 25, max_repairs=1)
    budget.spend("repair", "m")
    with pytest.raises(RepairLimitReached):
        budget.spend("retry:repair", "m")
    assert budget.spend("retry:qualify", "m") == 2  # other kinds go on
    assert budget.used_of_kind("repair") == 1 and budget.used_of_kind("qualify") == 1
