"""Provider types, stop errors, and the scrub applied to everything written to disk."""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


class ProviderError(RuntimeError):
    """One call gave no usable reply (after its counted retry)."""


class StopRun(ProviderError):
    """More calls would be wasted or are not allowed: the service latches and answers 503."""


class ProviderDown(StopRun):
    """The CLI cannot start or answered with an error envelope."""


class BudgetExceeded(StopRun):
    """The live-call cap is used up; the call was not made."""


class RepairLimitReached(ProviderError):
    """The repair starts of the run (retries included) are used up; the lead gets the rules."""


class DeadlineExceeded(ProviderError):
    """No start of this lead could finish before its deadline; the lead is answered 500."""


# A start is made only when it can run this long (or its full timeout, if shorter) before the
# deadline: a shorter start would spend a counted slot on a call that can hardly finish.
MIN_START_S = 60.0


class Deadline:
    """One deadline per lead, from the moment the service claimed it.

    Each start asks `grant(timeout)` for its timeout before it is counted. The time used is the
    larger of the clock and the sum of every timeout granted so far (a start may run its whole
    timeout), so all starts of one lead together never outlast `seconds`.
    """

    def __init__(self, seconds: float, clock: Callable[[], float] = time.monotonic):
        self.seconds = seconds
        self.clock = clock
        self.started = clock()
        self.granted = 0.0

    def used(self) -> float:
        return max(self.clock() - self.started, self.granted)

    def grant(self, timeout: float) -> float:
        left = self.seconds - self.used()
        if left < min(timeout, MIN_START_S):
            raise DeadlineExceeded(f"{left:.0f} s left of the {self.seconds:.0f} s lead deadline")
        given = min(timeout, left)
        self.granted += given
        return given


@dataclass(frozen=True)
class Completion:
    text: str
    requested_model: str
    reported_model: str
    cost_usd: float | None
    duration_ms: int | None
    envelope: dict[str, Any] = field(default_factory=dict)


class Provider(Protocol):
    name: str
    model: str

    def complete(
        self,
        system: str,
        user: str,
        kind: str = "call",
        item: str = "",
        deadline: Deadline | None = None,
    ) -> Completion: ...


# Fixed placeholders for the two per-call ids of the CLI envelope (CONVENTIONS 5.3).
SESSION_PLACEHOLDER = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeee1"
UUID_PLACEHOLDER = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeee2"
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
EMAIL_PLACEHOLDER = "<email>"
# the service refuses to start the claude-cli provider when one of these is set
OTHER_AUTH = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
)
# never passed to the CLI child: names with these prefixes (API keys, endpoints, cloud routes).
# CLAUDE_CODE_OAUTH_TOKEN is passed on: without it the CLI falls back to its own stored login,
# which may have expired (the first live start of docs-agent-demo failed exactly that way).
CHILD_ENV_DROP_PREFIXES = (
    "ANTHROPIC_",
    "AWS_",
    "CLAUDE_CODE_USE_",
    "GOOGLE_",
    "VERTEX_",
    "CLOUD_ML_",
)


def dropped_from_child(name: str) -> bool:
    return name.startswith(CHILD_ENV_DROP_PREFIXES)


def mask_emails(text: str) -> str:
    return EMAIL.sub(EMAIL_PLACEHOLDER, text)


def scrub(value: Any) -> Any:
    """Copy of value with session_id / uuid replaced and every e-mail masked, at any depth."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k == "session_id" and isinstance(v, str):
                out[k] = SESSION_PLACEHOLDER
            elif k == "uuid" and isinstance(v, str):
                out[k] = UUID_PLACEHOLDER
            else:
                out[mask_emails(k) if isinstance(k, str) else k] = scrub(v)
        return out
    if isinstance(value, list | tuple):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        return mask_emails(value)
    return value


_WRITE_LOCK = threading.Lock()


def append_row(path: Path, row: dict) -> None:
    """The only way records reach disk: scrubbed first, one JSON object per line."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(scrub(row), sort_keys=True) + "\n"
    with _WRITE_LOCK, path.open("a", encoding="utf-8") as fh:
        fh.write(line)


def read_rows(path: Path) -> list[dict]:
    path = Path(path)
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def reported_model(envelope: dict, requested: str) -> str:
    """Model that answered, from `modelUsage`; the requested one when listed or the map is empty
    (a failed call has an empty `modelUsage`)."""
    usage = envelope.get("modelUsage")
    if not isinstance(usage, dict) or not usage or requested in usage:
        return requested
    return ",".join(sorted(str(k) for k in usage))


def total_cost(envelope: dict) -> float | None:
    """total_cost_usd of the envelope (API-equivalent figure from the CLI, not money paid)."""
    cost = envelope.get("total_cost_usd")
    if isinstance(cost, int | float) and not isinstance(cost, bool):
        return float(cost)
    return None
