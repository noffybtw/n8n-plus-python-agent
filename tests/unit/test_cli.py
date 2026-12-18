from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from lead_agent.cli import main
from tests.helpers import ROOT

RAW_DEMO = ROOT / "results" / "20261218-offline" / "demo"


def test_demo_runs_offline_and_says_where_the_output_went(tmp_path, capsys):
    assert main(["demo", "--out", str(tmp_path / "demo")]) == 0
    printed = capsys.readouterr().out
    assert f"demo output written to {tmp_path / 'demo'}" in printed
    summary = json.loads((tmp_path / "demo" / "summary.json").read_text())
    assert summary == {
        "decisions": {"duplicate": 1, "needs review": 1, "not qualified": 8, "qualified": 11},
        "posts": 21,
        "threshold": 60,
    }
    assert "@" not in (tmp_path / "demo" / "replies.jsonl").read_text()


def test_the_demo_is_the_same_in_two_interpreters_with_different_hash_seeds(tmp_path):
    outs = []
    for seed in ("1", "2"):
        out = tmp_path / f"seed-{seed}"
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(ROOT)}
        subprocess.run(
            [sys.executable, "-m", "lead_agent", "demo", "--out", str(out)],
            cwd=tmp_path,
            env=env,
            check=True,
            capture_output=True,
        )
        outs.append((out / "replies.jsonl").read_bytes() + (out / "summary.json").read_bytes())
    assert outs[0] == outs[1]


@pytest.mark.skipif(not RAW_DEMO.is_dir(), reason="the raw demo files come with the results commit")
def test_the_demo_output_equals_the_committed_raw_files(tmp_path):
    main(["demo", "--out", str(tmp_path / "demo")])
    for name in ("replies.jsonl", "summary.json"):
        assert (tmp_path / "demo" / name).read_bytes() == (RAW_DEMO / name).read_bytes()


def test_bad_input_is_one_error_line_and_exit_two(tmp_path, capsys):
    assert main(["demo", "--leads", str(tmp_path / "missing.jsonl"), "--out", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("lead_agent demo: FileNotFoundError") and "Traceback" not in err


def test_the_threshold_command_prints_the_workflow_value(capsys):
    assert main(["threshold"]) == 0
    assert capsys.readouterr().out.strip() == "60"


def test_serve_refuses_the_cli_provider_with_another_auth_route(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY is set"):
        main(["serve", "--port", "1", "--provider", "claude-cli", "--calls", str(tmp_path / "c")])


def test_remaining_lists_the_leads_without_a_stored_answer(tmp_path):
    records = tmp_path / "service.jsonl"
    records.write_text(
        '{"ref": "L01", "outcome": "qualified"}\n{"ref": "L02", "outcome": "error"}\n'
    )
    out = tmp_path / "left.jsonl"
    assert main(["remaining", "--records", str(records), "--out", str(out)]) == 0
    refs = [json.loads(x)["lead"]["ref"] for x in out.read_text().splitlines()]
    assert refs[:2] == ["L02", "L03"] and len(refs) == 19


def test_two_cli_starts_fit_inside_the_node_timeout_of_the_workflow():
    from lead_agent.workflow import load_export, node

    node_ms = node(load_export(), "Qualify lead")["parameters"]["options"]["timeout"]
    parser_default = 120.0  # serve --cli-timeout
    assert 2 * parser_default * 1000 < node_ms < 330.0 * 1000  # poster waits longer than n8n
    src = (ROOT / "lead_agent" / "cli.py").read_text()
    assert "default=120.0" in src and "default=330.0" in src
