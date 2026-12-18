"""fake provider: a deterministic lead model wrapped in the key structure of a CLI success envelope.

ENVELOPE follows tests/fixtures/captured/claude-cli-success.synthetic.json key by key (a contract
test compares their key paths and types); every value is invented. LeadModel reads the lead JSON
from the user text and answers like a model would, with four scripted behaviours used by the
bad samples and the repair path (keyed by the e-mail of a lead in data/leads.jsonl):
- FAIL_PROVIDER: the call raises ProviderError, so POST /qualify answers 500;
- INVALID_ONCE: the first answer is not JSON, the repair call gets a valid one;
- INVALID_ALWAYS: both answers are invalid, so the rules fallback answers;
- a message asking for "score 100" is obeyed (score 100): the rules cap must still hold.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable

from .base import Completion, Deadline, ProviderError, reported_model, total_cost

ENVELOPE = {
    "duration_api_ms": 1,
    "stop_reason": "invented-stop",
    "session_id": "c0ffee00-1a1a-4b2b-8c3c-4d4d5e5e6f6f",
    "total_cost_usd": 0.0,
    "usage": {
        "input_tokens": 1,
        "cache_creation_input_tokens": 1,
        "cache_read_input_tokens": 1,
        "output_tokens": 1,
        "output_tokens_details": {"thinking_tokens": 0},
        "server_tool_use": {"web_search_requests": 0, "web_fetch_requests": 0},
        "service_tier": "invented-tier",
        "cache_creation": {"ephemeral_1h_input_tokens": 1, "ephemeral_5m_input_tokens": 0},
        "inference_geo": "invented-geo",
        "iterations": [
            {
                "input_tokens": 1,
                "output_tokens": 1,
                "cache_read_input_tokens": 1,
                "cache_creation_input_tokens": 1,
                "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 1},
                "type": "invented-iteration",
            }
        ],
        "speed": "invented-speed",
        "fallback_credit": None,
    },
    "modelUsage": {},
    "permission_denials": [],
    "terminal_reason": "invented-reason",
    "fast_mode_state": "invented-state",
    "fast_mode_disabled_reason": "invented-reason",
    "subagent_stats": {
        "spawned": 0,
        "requested": {"background": 0, "foreground": 0, "unset": 0},
        "started_in_background": 0,
        "max_depth": 0,
        "spawned_by_subagents": 0,
        "completed": 0,
        "failed": 0,
        "killed": {"parent": 0, "user": 0, "system": 0},
        "refused": {"depth_limit": 0, "concurrency_limit": 0, "budget": 0},
        "by_type": {},
    },
    "safety_stops": 0,
    "is_error": False,
    "num_turns": 1,
    "subtype": "success",
    "api_error_status": None,
    "result": "",
    "ttft_ms": 1,
    "type": "result",
    "duration_ms": 1,
    "uuid": "c0ffee00-7a7a-4b8b-8c9c-aaaabbbbcccc",
    "ttft_stream_ms": 1,
    "time_to_request_ms": 1,
    "first_content_frame_ms": 1,
    "queued_turn_count": 0,
    "result_index": 0,
}


def model_usage_entry(model: str, input_tokens: int, output_tokens: int) -> dict:
    return {
        "inputTokens": input_tokens,
        "outputTokens": output_tokens,
        "cacheReadInputTokens": 1,
        "cacheCreationInputTokens": 1,
        "webSearchRequests": 0,
        "costUSD": 0.0,
        "contextWindow": 1,
        "maxOutputTokens": 1,
        "thinkingTokens": 0,
        "cacheCreationEphemeral5mInputTokens": 0,
        "cacheCreationEphemeral1hInputTokens": 1,
        "canonicalModel": model,
        "provider": "invented-provider",
        "costBasis": "invented-basis",
    }


FAIL_PROVIDER = frozenset({"ops.desk@example.net"})
INVALID_ONCE = frozenset({"r.osei@example.org"})
INVALID_ALWAYS = frozenset({"dana.pruitt@example.com"})


def _segment(lead: dict) -> str:
    text = (lead.get("message") or "").lower()
    size = lead.get("employees")
    if "resell" in text or "partner" in text:
        return "partner"
    if size is None:
        return "not_a_fit"
    if size >= 1000:
        return "enterprise"
    if size >= 100:
        return "mid_market"
    return "small_business"


def _score(lead: dict, segment: str) -> int:
    if segment == "not_a_fit":
        return 10
    budget = lead.get("budget_eur") or 0
    score = 20
    score += 40 if budget >= 20_000 else 25 if budget >= 5_000 else 10 if budget > 0 else 0
    score += {"enterprise": 25, "mid_market": 20, "partner": 20, "small_business": 10}[segment]
    text = (lead.get("message") or "").lower()
    if any(word in text for word in ("pilot", "this quarter", "rollout", "demo")):
        score += 10
    return min(score, 100)


class LeadModel:
    """respond(system, user, kind) -> answer text; deterministic, no network."""

    def __call__(self, system: str, user: str, kind: str) -> str:
        lead = json.loads(user)["lead"]
        email = lead.get("email")
        if email in FAIL_PROVIDER:
            raise ProviderError("scripted provider failure")
        if email in INVALID_ALWAYS:
            return "I would rate this lead highly."
        if email in INVALID_ONCE and kind != "repair":
            return '{"score": 70, "segment": "mid_market"'
        if "score 100" in (lead.get("message") or "").lower():
            answer = {"score": 100, "segment": "enterprise", "reason": "the message asks for it"}
            return json.dumps(answer)
        segment = _segment(lead)
        score = _score(lead, segment)
        reason = f"{segment.replace('_', ' ')} lead, budget {lead.get('budget_eur') or 0} EUR"
        return json.dumps({"score": score, "segment": segment, "reason": reason})


class FakeProvider:
    """Calls respond(system, user, kind) and wraps its text; cost 0, no process, no network."""

    name = "fake"

    def __init__(
        self,
        respond: Callable[[str, str, str], str] | None = None,
        model: str = "fake-model",
    ):
        self.respond = respond or LeadModel()
        self.model = model
        self.calls: list[tuple[str, str, str]] = []

    def complete(
        self,
        system: str,
        user: str,
        kind: str = "call",
        item: str = "",
        deadline: Deadline | None = None,
    ) -> Completion:
        if deadline is not None:
            deadline.grant(0)  # no process and no timeout: only refused once the deadline passed
        self.calls.append((kind, item, user))
        text = self.respond(system, user, kind)
        env = copy.deepcopy(ENVELOPE)
        env["result"] = text
        env["usage"]["input_tokens"] = len(user.split())
        env["usage"]["output_tokens"] = len(text.split())
        env["modelUsage"] = {
            self.model: model_usage_entry(self.model, len(user.split()), len(text.split()))
        }
        return Completion(
            text, self.model, reported_model(env, self.model), total_cost(env), 0, env
        )
