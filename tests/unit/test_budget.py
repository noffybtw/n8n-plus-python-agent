from __future__ import annotations

import json
import multiprocessing
import time

import pytest

from lead_agent.providers import HARD_CAP, BudgetExceeded, CallBudget


def test_the_hard_cap_is_twenty_five_and_cannot_be_raised(tmp_path):
    assert HARD_CAP == 25
    with pytest.raises(ValueError):
        CallBudget(tmp_path / "c.jsonl", 26)


def test_every_kind_counts_and_call_n_plus_one_is_refused(tmp_path):
    b = CallBudget(tmp_path / "c.jsonl", 3, now=lambda: "2026-01-01T00:00:00+00:00")
    assert [b.spend(k, "m", "L01") for k in ("qualify", "retry", "repair")] == [1, 2, 3]
    with pytest.raises(BudgetExceeded):
        b.spend("qualify", "m")
    lines = [json.loads(x) for x in (tmp_path / "c.jsonl").read_text().splitlines()]
    assert [x["kind"] for x in lines] == ["qualify", "retry", "repair"]
    assert b.used_of_kind("repair") == 1 and lines[0]["ts"].startswith("2026-01-01")


def slow_now() -> str:
    # runs between the count and the append: it widens the window a lost lock would leave open
    time.sleep(0.003)
    return "2026-01-01T00:00:00+00:00"


def _spend_many(path, n, out):
    b = CallBudget(path, 25, now=slow_now)
    got = 0
    for _ in range(n):
        try:
            b.spend("qualify", "m")
            got += 1
        except BudgetExceeded:
            pass
    out.put(got)


def test_processes_on_one_counter_never_pass_the_cap(tmp_path):
    path = tmp_path / "c.jsonl"
    q = multiprocessing.get_context("fork").Queue()
    procs = [
        multiprocessing.get_context("fork").Process(target=_spend_many, args=(path, 10, q))
        for _ in range(4)
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join()
    assert sum(q.get() for _ in procs) == 25
    ns = [json.loads(x)["n"] for x in path.read_text().splitlines()]
    assert sorted(ns) == list(range(1, 26))
