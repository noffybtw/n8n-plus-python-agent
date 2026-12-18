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


def test_the_live_part_is_marked_not_run_in_readme_results_and_live():
    marker = "part two, not run yet"
    for path in ("README.md", "docs/RESULTS.md", "docs/LIVE.md"):
        assert marker in (ROOT / path).read_text(), path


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
