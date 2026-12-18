"""LLM providers: fake (default, offline) and claude-cli (live, counted against the cap)."""

from .base import (
    OTHER_AUTH,
    BudgetExceeded,
    Completion,
    Deadline,
    DeadlineExceeded,
    Provider,
    ProviderDown,
    ProviderError,
    RepairLimitReached,
    StopRun,
    append_row,
    read_rows,
    scrub,
)
from .budget import HARD_CAP, CallBudget
from .claude_cli import DEFAULT_MODEL, ClaudeCliProvider
from .fake import FakeProvider, LeadModel

__all__ = [
    "DEFAULT_MODEL",
    "HARD_CAP",
    "OTHER_AUTH",
    "BudgetExceeded",
    "CallBudget",
    "ClaudeCliProvider",
    "Completion",
    "Deadline",
    "DeadlineExceeded",
    "FakeProvider",
    "LeadModel",
    "Provider",
    "ProviderDown",
    "ProviderError",
    "RepairLimitReached",
    "StopRun",
    "append_row",
    "read_rows",
    "scrub",
]
