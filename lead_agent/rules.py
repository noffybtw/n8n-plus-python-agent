"""Business rules in code, applied after the model and never decided by it.

- A lead without every field in REQUIRED_FOR_QUALIFICATION gets its score capped at
  MISSING_FIELDS_CAP, whatever the message says. The cap sits below the qualification threshold,
  which lives in one place only: the IF node "Score at or above threshold" of
  workflows/lead-qualification.json (a test checks the cap stays below it).
- The rules fallback answers when the model gives no valid answer after the one repair call; it
  reads only the structured fields, never the message text.
"""

from __future__ import annotations

from .schema import Lead, ModelAnswer, Segment

REQUIRED_FOR_QUALIFICATION = ("name", "company", "employees", "budget_eur")
MISSING_FIELDS_CAP = 30


def missing_fields(lead: Lead) -> list[str]:
    return [name for name in REQUIRED_FOR_QUALIFICATION if getattr(lead, name) is None]


def apply_rules(lead: Lead, answer: ModelAnswer) -> tuple[ModelAnswer, bool]:
    """The answer with the missing-fields cap applied; True when the cap changed the score."""
    missing = missing_fields(lead)
    if not missing or answer.score <= MISSING_FIELDS_CAP:
        return answer, False
    reason = f"capped: missing {', '.join(missing)}; model said: {answer.reason}"
    capped = ModelAnswer(score=MISSING_FIELDS_CAP, segment=answer.segment, reason=reason[:240])
    return capped, True


def segment_by_size(employees: int | None) -> Segment:
    if employees is None:
        return Segment.NOT_A_FIT
    if employees >= 1000:
        return Segment.ENTERPRISE
    if employees >= 100:
        return Segment.MID_MARKET
    return Segment.SMALL_BUSINESS


def rules_fallback(lead: Lead) -> ModelAnswer:
    """Deterministic score from budget and size only (the message text is not read)."""
    score = 0
    budget = lead.budget_eur or 0
    if budget >= 20_000:
        score += 50
    elif budget >= 5_000:
        score += 30
    elif budget > 0:
        score += 10
    segment = segment_by_size(lead.employees)
    score += {
        Segment.ENTERPRISE: 30,
        Segment.MID_MARKET: 25,
        Segment.SMALL_BUSINESS: 15,
        Segment.NOT_A_FIT: 0,
    }[segment]
    reason = f"rules fallback: budget {budget} EUR, size segment {segment.value}"
    return ModelAnswer(score=min(score, 100), segment=segment, reason=reason)
