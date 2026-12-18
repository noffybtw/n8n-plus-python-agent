"""Hard cap on live calls: one line per counted CLI start in a counter file, under a lock."""

from __future__ import annotations

import datetime as dt
import fcntl
import json
from collections.abc import Callable
from pathlib import Path

from .base import BudgetExceeded

HARD_CAP = 25  # docs/LIVE.md: 20 qualification calls + up to 5 repair calls


def utc_now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


class CallBudget:
    """Refuses start N+1 of a cap of N. Every kind counts: qualify, repair and retry.

    Count and append happen under one exclusive `flock`, so two processes on one counter file
    cannot both take the last slot.
    """

    def __init__(self, path: Path, cap: int, now: Callable[[], str] = utc_now):
        if not 0 <= cap <= HARD_CAP:
            raise ValueError(f"cap must be between 0 and {HARD_CAP}, got {cap}")
        self.path = Path(path)
        self.cap = cap
        self.now = now

    def _lines(self) -> list[dict]:
        if not self.path.is_file():
            return []
        text = self.path.read_text(encoding="utf-8")
        return [json.loads(x) for x in text.splitlines() if x.strip()]

    def used(self) -> int:
        return len(self._lines())

    def used_of_kind(self, kind: str) -> int:
        return sum(1 for line in self._lines() if line.get("kind") == kind)

    def spend(self, kind: str, model: str, item: str = "") -> int:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a+", encoding="utf-8") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                fh.seek(0)
                used = sum(1 for line in fh if line.strip())
                if used >= self.cap:
                    raise BudgetExceeded(f"live-call cap {self.cap} reached ({used} counted calls)")
                n = used + 1
                fh.seek(0, 2)
                entry = {"n": n, "kind": kind, "model": model, "item": item, "ts": self.now()}
                fh.write(json.dumps(entry, sort_keys=True) + "\n")
                fh.flush()
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
        return n
