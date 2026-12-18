"""Promises of the README and docs that a test can hold."""

from __future__ import annotations

import re

from tests.helpers import ROOT

README = (ROOT / "README.md").read_text()
HEADINGS = [
    "## What it does",
    "## Architecture",
    "## Key decisions",
    "## How quality is checked",
    "## Failure modes and limits",
    "## Run it",
    "## Stack",
    "## How this was built",
    "## License",
]


def test_the_readme_has_every_template_heading_in_order():
    positions = [README.index(h) for h in HEADINGS]
    assert positions == sorted(positions)


def test_the_old_not_run_yet_wording_is_gone_and_the_live_runs_have_one_spelling():
    for path in ("README.md", "docs/RESULTS.md", "docs/LIVE.md"):
        text = (ROOT / path).read_text()
        for old in ("part two, not run yet", "Nothing ran live yet", "no live run yet"):
            assert old not in text, (path, old)
    live = (ROOT / "docs" / "LIVE.md").read_text()
    assert live.startswith("# Live qualification run (run on 2026-12-18)\n")
    assert "\n## What happened\n" in live and "results/live/run-1/" in live
    assert "Used: 25 of 25 in run 1" in (ROOT / "docs" / "RESULTS.md").read_text()
    assert "results/live" in README and "not accuracy on real leads" in README


def test_the_fakes_are_labelled_as_not_captured_and_the_swap_as_not_run():
    assert "not captured and not checked against Google" in README
    sheets = (ROOT / "fakes" / "sheets_api.py").read_text()
    assert "as remembered by the builder,\nnot captured, not checked against Google" in sheets
    meta = (ROOT / "tests" / "fixtures" / "sheets" / "values-append-response.meta.json").read_text()
    assert "not captured, not checked against Google" in meta
    assert (
        (ROOT / "docs" / "SWAP-TO-GOOGLE.md")
        .read_text()
        .startswith("# Swapping the fakes for Google Sheets and a real mailbox (not run)")
    )


def test_no_compose_file_and_the_decisions_say_why():
    assert not list(ROOT.glob("docker-compose*")) and not list(ROOT.glob("compose.y*ml"))
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text()
    assert "No docker-compose.yml" in decisions and "No replay provider" in decisions
    assert "No `actions/setup-node` in CI" in decisions


def test_ci_runs_the_same_n8n_script_with_pinned_actions_and_no_secrets():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "bash scripts/n8n_local.sh" in ci and "n8n@2.49.9" in ci and "secrets." not in ci
    for uses in re.findall(r"uses: (\S+)", ci):
        assert re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", uses)
    assert "sha256sum -c" in ci


def test_every_runtime_dependency_is_in_the_readme_stack_and_decisions():
    stack = README.split("## Stack", 1)[1].split("\n## ", 1)[0]
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text()
    for dep in ("fastapi", "uvicorn", "pydantic", "httpx"):
        assert f"- {dep} - " in stack and f"- {dep}: " in decisions


def test_the_readme_states_the_no_lost_lead_rule_the_workflow_follows():
    table = README.split("## Key decisions", 1)[1].split("\n## ", 1)[0]
    assert (
        "Every first post of a lead ends in exactly one of: one sheet row with its status" in table
    )
    assert "nothing is lost silently" not in README
    assert "The row is written before the draft." in README
    assert '"row written, draft failed"' in README and "`POST /release`" in README


def test_a_stop_condition_is_not_described_as_letting_the_batch_go_on():
    for path in ("docs/DECISIONS.md", "docs/LIVE.md"):
        text = (ROOT / path).read_text()
        assert "the batch goes on" not in text, path
        assert "stop" in text.lower() and "503" in text, path


def test_the_limits_name_what_ci_and_the_local_run_did_not_show():
    limits = README.split("## Failure modes and limits", 1)[1].split("\n## ", 1)[0]
    for words in (
        "CI has never run on a GitHub runner",
        "npx resolves n8n's dependency tree from npm at run time",
        "the SHAs of the pinned GitHub actions were not re-resolved",
        "needs Node 24 first on PATH and stops with exit code four",
        "refuses an output directory that is not empty (exit code two)",
        "every n8n command starts with `env -i` and an explicit list",
    ):
        assert words in limits, words
