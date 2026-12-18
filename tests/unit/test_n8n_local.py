"""Guards of scripts/n8n_local.sh that stop before any service or n8n starts."""

from __future__ import annotations

import os
import re
import subprocess

from tests.helpers import ROOT

SCRIPT = ROOT / "scripts" / "n8n_local.sh"
TEXT = SCRIPT.read_text()


def run(tmp_path, node_version: str, out_dir, **env):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    node = bin_dir / "node"
    node.write_text(f"#!/bin/sh\necho {node_version}\n")
    node.chmod(0o755)
    full = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        **env,
    }
    return subprocess.run(
        ["bash", str(SCRIPT), str(out_dir)], env=full, capture_output=True, text=True, timeout=30
    )


def test_node_other_than_v24_stops_with_exit_four_and_one_line(tmp_path):
    proc = run(tmp_path, "v22.22.0", tmp_path / "out")
    assert proc.returncode == 4
    assert proc.stdout.splitlines() == [
        "n8n_local: Node v24.x is needed first on PATH, found 'v22.22.0'"
    ]
    assert not (tmp_path / "out").exists()


def test_an_out_dir_that_is_not_empty_is_refused_with_exit_two(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "responses.jsonl").write_text("{}\n")
    proc = run(tmp_path, "v24.24.0", out)
    assert proc.returncode == 2
    assert "is not empty: refusing" in proc.stdout
    assert (out / "responses.jsonl").read_text() == "{}\n"


def test_an_unknown_fault_is_refused(tmp_path):
    assert run(tmp_path, "v24.24.0", tmp_path / "o", FAULT="disk-full").returncode == 2


def test_every_n8n_command_gets_only_the_listed_environment():
    calls = [line for line in TEXT.splitlines() if "$N8N_CMD" in line and "N8N_CMD=" not in line]
    assert calls and all('"${n8n_env[@]}" $N8N_CMD' in line for line in calls)
    listed = TEXT.split("n8n_env=(env -i ", 1)[1].split(")\n", 1)[0]
    names = re.findall(r"\b([A-Z][A-Z0-9_]+)=", listed)
    assert sorted(set(names) - {n for n in names if n.startswith("N8N_")}) == [
        "HOME",
        "LEAD_SERVICE_URL",
        "PATH",
        "SHEETS_API_URL",
        "SHEET_ID",
        "TMPDIR",
    ]
    assert "export N8N_" not in TEXT and "export LEAD_SERVICE_URL" not in TEXT
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in listed and os.sep  # nothing else reaches n8n
