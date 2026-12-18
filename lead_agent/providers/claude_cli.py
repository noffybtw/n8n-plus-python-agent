"""claude-cli provider: one `claude -p` process per call (CONVENTIONS 5.1).

Flags as confirmed with `claude --help` (claude CLI 2.1.299): no tools, no MCP servers, no
settings files, no CLAUDE.md / skills / plugins / hooks, no slash commands, no session file. The
system text goes in `--system-prompt`, the lead on stdin, and every call runs in a fresh empty
temp directory (left in place). Each attempt is counted before the process starts. A timeout or
an unreadable reply gets one retry (counted too, as `retry:<kind>`); an error envelope, a binary
that cannot start, or a non-zero exit with nothing on stdout raises ProviderDown without a retry.
With a lead deadline, every attempt first asks it for its timeout: an attempt that could not
finish before the deadline is not started (DeadlineExceeded, nothing counted). The child
environment never holds an API key, another endpoint or a cloud route (`dropped_from_child`);
the subscription token CLAUDE_CODE_OAUTH_TOKEN is kept.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from typing import Any

from .base import (
    Completion,
    Deadline,
    ProviderDown,
    ProviderError,
    dropped_from_child,
    mask_emails,
    reported_model,
    total_cost,
)
from .budget import CallBudget

BASE_ARGS = (
    "-p",
    "--output-format",
    "json",
    "--tools",
    "",
    "--strict-mcp-config",
    "--mcp-config",
    '{"mcpServers":{}}',
    "--restricted",
    "--safe-mode",
    "--disable-slash-commands",
    "--no-session-persistence",
)
DEFAULT_MODEL = "claude-sonnet-5-5"


def read_envelope(stdout: str) -> dict:
    """The result envelope as a dict; ValueError when stdout is not one, ProviderDown when it is
    an error envelope (checked before the result text, so `result: null` stops too)."""
    data = json.loads(stdout)
    if not isinstance(data, dict) or data.get("type") != "result":
        raise ValueError("not a claude CLI result envelope")
    if data.get("is_error") is True:
        reason = mask_emails(str(data.get("result")))[:200]
        raise ProviderDown(f"the claude CLI returned an error envelope: {reason}")
    if not isinstance(data.get("result"), str) or not isinstance(data.get("is_error"), bool):
        raise ValueError("result envelope without result text or is_error flag")
    return data


def child_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    src = os.environ if env is None else env
    return {k: v for k, v in src.items() if not dropped_from_child(k)}


class ClaudeCliProvider:
    name = "claude-cli"

    def __init__(
        self,
        budget: CallBudget,
        model: str = DEFAULT_MODEL,
        timeout_s: float = 180,
        executable: str = "claude",
        runner: Callable[..., Any] = subprocess.run,
        workdir_factory: Callable[[], str] = lambda: tempfile.mkdtemp(prefix="lead-agent-cli-"),
        retries: int = 1,
    ):
        self.model = model
        self.budget = budget
        self.timeout_s = timeout_s
        self.executable = executable
        self.runner = runner
        self.workdir_factory = workdir_factory
        self.retries = retries

    def argv(self, system: str) -> list[str]:
        return [self.executable, *BASE_ARGS, "--model", self.model, "--system-prompt", system]

    def _attempt(
        self, system: str, user: str, kind: str, item: str, deadline: Deadline | None
    ) -> Completion | None:
        timeout = deadline.grant(self.timeout_s) if deadline is not None else self.timeout_s
        self.budget.spend(kind, self.model, item)
        try:
            proc = self.runner(
                self.argv(system),
                input=user,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=self.workdir_factory(),
                env=child_env(),
                check=False,
            )
        except subprocess.TimeoutExpired:
            return None
        except OSError as exc:
            raise ProviderDown(f"cannot start {self.executable!r}: {type(exc).__name__}") from None
        if proc.returncode != 0 and not (proc.stdout or "").strip():
            raise ProviderDown(f"the claude CLI exited with code {proc.returncode} and no output")
        try:
            env = read_envelope(proc.stdout)
        except (ValueError, TypeError, RecursionError):
            return None
        duration = env.get("duration_ms")
        return Completion(
            text=env["result"],
            requested_model=self.model,
            reported_model=reported_model(env, self.model),
            cost_usd=total_cost(env),
            duration_ms=int(duration) if isinstance(duration, int | float) else None,
            envelope=env,
        )

    def complete(
        self,
        system: str,
        user: str,
        kind: str = "call",
        item: str = "",
        deadline: Deadline | None = None,
    ) -> Completion:
        done = self._attempt(system, user, kind, item, deadline)
        for _ in range(self.retries):
            if done is not None:
                break
            done = self._attempt(system, user, f"retry:{kind}", item, deadline)
        if done is None:
            raise ProviderError(f"no valid reply from the claude CLI for {item or kind!r}")
        return done
