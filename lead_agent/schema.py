"""Strict shapes: the lead a form posts, the model answer, the service reply."""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator

EMAIL_SHAPE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
REF_SHAPE = re.compile(r"[A-Z0-9-]{1,16}")


class Segment(StrEnum):
    ENTERPRISE = "enterprise"
    MID_MARKET = "mid_market"
    SMALL_BUSINESS = "small_business"
    PARTNER = "partner"
    NOT_A_FIT = "not_a_fit"


class Lead(BaseModel):
    """One form submission. Only `email` and `message` are needed to accept it (they make the
    lead_hash); the other fields may be missing, and rules.py caps the score when they are."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    ref: str | None = Field(default=None, max_length=16)
    name: str | None = Field(default=None, max_length=80)
    email: str = Field(max_length=120)
    company: str | None = Field(default=None, max_length=120)
    employees: int | None = Field(default=None, ge=1, le=100_000)
    budget_eur: int | None = Field(default=None, ge=0, lt=100_000)
    message: str = Field(min_length=1, max_length=2000)

    @field_validator("email")
    @classmethod
    def _email_shape(cls, value: str) -> str:
        if not EMAIL_SHAPE.fullmatch(value):
            raise ValueError("not an e-mail address")
        return value

    @field_validator("ref")
    @classmethod
    def _ref_shape(cls, value: str | None) -> str | None:
        if value is not None and not REF_SHAPE.fullmatch(value):
            raise ValueError("ref is 1-16 characters of A-Z, 0-9 and '-'")
        return value

    @field_validator("name", "company")
    @classmethod
    def _blank_is_missing(cls, value: str | None) -> str | None:
        return value or None


class ModelAnswer(BaseModel):
    """What the model must return: exactly these three keys, nothing else."""

    model_config = ConfigDict(extra="forbid", strict=True)

    score: int = Field(ge=0, le=100)
    segment: Segment
    reason: str = Field(min_length=1, max_length=240)


class QualifyResponse(BaseModel):
    """Reply of POST /qualify. `source` says who produced score and segment."""

    lead_hash: str
    duplicate: bool
    score: int | None = None
    segment: Segment | None = None
    reason: str | None = None
    source: str | None = None  # "model" | "model+repair" | "rules"
    capped: bool = False
    missing_fields: list[str] = Field(default_factory=list)
    repair_calls: int = 0


class LeadRef(BaseModel):
    """Body of POST /release and POST /draft-failed: the lead_hash of a /qualify reply."""

    model_config = ConfigDict(extra="forbid", strict=True)

    lead_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
