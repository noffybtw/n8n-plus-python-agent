"""claude-cli provider against an injected runner (no `claude` process is ever started here)."""

from __future__ import annotations

import copy
import json
import subprocess

import pytest

from lead_agent.app import create_app
from lead_agent.providers import (
    BudgetExceeded,
    CallBudget,
    ClaudeCliProvider,
    ProviderDown,
    ProviderError,
)
from lead_agent.providers.base import EMAIL_PLACEHOLDER, SESSION_PLACEHOLDER, UUID_PLACEHOLDER
from lead_agent.providers.claude_cli import child_env
from lead_agent.providers.fake import ENVELOPE
from tests.helpers import BAD, client_for, lead, load_captured

ANSWER = '{"score": 66, "segment": "mid_market", "reason": "fits"}'


def envelope(text: str, **extra) -> str:
    env = copy.deepcopy(load_captured("claude-cli-success.synthetic.json"))
    env["result"] = text
    env.update(extra)
    return json.dumps(env)


class Runner:
    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        out = self.outputs.pop(0)
        if isinstance(out, BaseException):
            raise out
        if isinstance(out, tuple):
            return subprocess.CompletedProcess(argv, out[0], out[1], "")
        return subprocess.CompletedProcess(argv, 0, out, "")


def provider(tmp_path, runner, cap=5):
    return ClaudeCliProvider(
        CallBudget(tmp_path / "calls.jsonl", cap), runner=runner, workdir_factory=lambda: "/x"
    )


def paths(v, p="$"):
    if isinstance(v, dict):
        out = [(p, "dict")]
        for k, x in v.items():
            out += paths(x, f"{p}.{k}")
        return out
    if isinstance(v, list):
        return [(p, "list")] + [y for i, x in enumerate(v) for y in paths(x, f"{p}[{i}]")]
    return [(p, "number" if type(v).__name__ in ("int", "float") else type(v).__name__)]


def test_fake_envelope_has_the_key_structure_of_the_synthetic_success_fixture():
    fixture = load_captured("claude-cli-success.synthetic.json")
    fixture["modelUsage"] = {}
    fixture["usage"]["iterations"][0]["type"] = "x"
    assert paths(ENVELOPE) == paths(fixture)


def test_the_command_line_has_no_tools_no_settings_and_the_lead_on_stdin(tmp_path):
    run = Runner(envelope(ANSWER))
    done = provider(tmp_path, run).complete("SYS", '{"lead": {}}', kind="qualify", item="L01")
    argv, kw = run.calls[0]
    assert argv[:2] == ["claude", "-p"] and argv[argv.index("--tools") + 1] == ""
    for flag in ("--restricted", "--safe-mode", "--strict-mcp-config", "--no-session-persistence"):
        assert flag in argv
    assert argv[argv.index("--model") + 1] == "claude-sonnet-5-5"
    assert argv[-2:] == ["--system-prompt", "SYS"] and kw["input"] == '{"lead": {}}'
    assert done.text == ANSWER and done.cost_usd == 0.0241


def test_the_child_keeps_the_subscription_token_and_drops_every_other_auth_route():
    parent = {
        "PATH": "/usr/bin",
        "CLAUDE_CODE_OAUTH_TOKEN": "token-value",
        "ANTHROPIC_API_KEY": "x",
        "ANTHROPIC_BASE_URL": "x",
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "CLAUDE_CODE_USE_FOUNDRY": "1",
        "AWS_BEARER_TOKEN_BEDROCK": "x",
        "GOOGLE_APPLICATION_CREDENTIALS": "x",
    }
    assert child_env(parent) == {"PATH": "/usr/bin", "CLAUDE_CODE_OAUTH_TOKEN": "token-value"}


def test_an_error_envelope_stops_without_a_retry(tmp_path):
    err = load_captured("claude-cli-error-auth.json")
    run = Runner(json.dumps(err))
    p = provider(tmp_path, run)
    with pytest.raises(ProviderDown):
        p.complete("S", "U")
    assert p.budget.used() == 1


def test_bad_sample_truncated_json_is_retried_once_then_fails(tmp_path):
    truncated = (BAD / "claude_cli_truncated.json").read_text()
    run = Runner(truncated, truncated)
    p = provider(tmp_path, run)
    with pytest.raises(ProviderError):
        p.complete("S", "U", kind="qualify")
    kinds = [json.loads(x)["kind"] for x in (tmp_path / "calls.jsonl").read_text().splitlines()]
    assert kinds == ["qualify", "retry:qualify"]


def test_a_non_zero_exit_with_no_output_and_a_missing_binary_stop_at_once(tmp_path):
    with pytest.raises(ProviderDown):
        provider(tmp_path, Runner((1, ""))).complete("S", "U")
    with pytest.raises(ProviderDown):
        provider(tmp_path / "b", Runner(FileNotFoundError())).complete("S", "U")


def test_the_cap_refuses_the_next_start_before_it_happens(tmp_path):
    run = Runner(envelope(ANSWER), envelope(ANSWER))
    p = provider(tmp_path, run, cap=1)
    p.complete("S", "U")
    with pytest.raises(BudgetExceeded):
        p.complete("S", "U")
    assert len(run.calls) == 1


def test_raw_session_ids_and_addresses_of_a_live_reply_never_reach_disk(tmp_path):
    raw_session = "f00dfeed-1111-4aaa-8bbb-cafecafecafe"
    raw_uuid = "beefbeef-2222-4ccc-9ddd-facefaceface"
    leaky = envelope(
        '{"score": 70, "segment": "mid_market", "reason": "write to account.owner@example.org"}',
        session_id=raw_session,
        uuid=raw_uuid,
        modelUsage={"claude-sonnet-5-5": {"costUSD": 0.01, "note": "billing@example.com"}},
    )
    records = tmp_path / "service.jsonl"
    budget = CallBudget(tmp_path / "calls.jsonl", 5)
    p = ClaudeCliProvider(budget, runner=Runner(leaky), workdir_factory=lambda: "/x")
    client = client_for(create_app(p, records=records))
    resp = client.post("/qualify", json=lead("L01"))
    assert resp.status_code == 200 and resp.json()["reason"] == "write to <email>"
    written = "".join(f.read_text() for f in tmp_path.iterdir() if f.is_file())
    for raw in (raw_session, raw_uuid, "account.owner@", "billing@", lead("L01")["email"]):
        assert raw not in written
    assert SESSION_PLACEHOLDER in written and UUID_PLACEHOLDER in written
    assert EMAIL_PLACEHOLDER in written
