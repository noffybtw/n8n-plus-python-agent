from __future__ import annotations

import pytest
from pydantic import ValidationError

from lead_agent.schema import Lead, ModelAnswer, Segment
from tests.helpers import lead


def test_a_full_lead_from_the_data_file_validates():
    m = Lead.model_validate(lead("L01"))
    assert m.ref == "L01" and m.employees == 240 and m.budget_eur == 18000


def test_only_email_and_message_are_needed_to_accept_a_lead():
    m = Lead.model_validate({"email": "a.b@example.com", "message": "hello"})
    assert m.name is None and m.company is None and m.budget_eur is None


@pytest.mark.parametrize(
    "change",
    [
        {"email": "not-an-address"},
        {"message": ""},
        {"budget_eur": 100_000},
        {"budget_eur": -1},
        {"employees": 0},
        {"ref": "lower-case"},
        {"unexpected": "field"},
    ],
)
def test_a_lead_outside_the_schema_is_refused(change):
    with pytest.raises(ValidationError):
        Lead.model_validate({**lead("L02"), **change})


def test_blank_name_and_company_count_as_missing():
    m = Lead.model_validate({"email": "a@example.org", "message": "x", "name": " ", "company": ""})
    assert m.name is None and m.company is None


def test_the_model_answer_has_exactly_three_keys_and_a_fixed_segment_enum():
    ok = ModelAnswer.model_validate_json('{"score": 70, "segment": "partner", "reason": "fits"}')
    assert ok.segment is Segment.PARTNER
    for bad in (
        '{"score": 70, "segment": "partner"}',
        '{"score": 70, "segment": "partner", "reason": "x", "qualified": true}',
        '{"score": 101, "segment": "partner", "reason": "x"}',
        '{"score": "70", "segment": "partner", "reason": "x"}',
        '{"score": 70, "segment": "vip", "reason": "x"}',
    ):
        with pytest.raises(ValidationError):
            ModelAnswer.model_validate_json(bad)
