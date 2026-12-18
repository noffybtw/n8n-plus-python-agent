from __future__ import annotations

import json

import pytest

from lead_agent.providers import FakeProvider, ProviderError
from lead_agent.qualify import SYSTEM, AnswerProblem, Qualifier, parse_answer
from lead_agent.schema import Lead, Segment
from tests.helpers import lead

GOOD = '{"score": 72, "segment": "mid_market", "reason": "clear need"}'


def scripted(*answers):
    seq = list(answers)

    def respond(system, user, kind):
        nxt = seq.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    return FakeProvider(respond)


def test_parse_answer_accepts_plain_and_fenced_json():
    assert parse_answer(GOOD).score == 72
    assert parse_answer("```json\n" + GOOD + "\n```").segment is Segment.MID_MARKET


@pytest.mark.parametrize("text", ["", "score: 80", "[1, 2]", '{"score": 72}', GOOD[:-1]])
def test_parse_answer_refuses_anything_else_with_a_reason(text):
    with pytest.raises(AnswerProblem) as exc:
        parse_answer(text)
    assert str(exc.value)


def test_a_valid_first_answer_needs_no_repair():
    p = scripted(GOOD)
    out = Qualifier(p).qualify(Lead.model_validate(lead("L01")))
    assert (out.source, out.repair_calls, out.answer.score) == ("model", 0, 72)
    assert [c[0] for c in p.calls] == ["qualify"]


def test_an_invalid_answer_gets_one_counted_repair_call():
    p = scripted("not json", GOOD)
    out = Qualifier(p).qualify(Lead.model_validate(lead("L01")))
    assert (out.source, out.repair_calls, out.answer.score) == ("model+repair", 1, 72)
    assert [c[0] for c in p.calls] == ["qualify", "repair"]
    repair_user = json.loads(p.calls[1][2])
    assert repair_user["previous_answer"] == "not json" and repair_user["problems"]


def test_invalid_twice_ends_with_the_rules_and_no_third_call():
    p = scripted("nope", '{"score": 200}')
    out = Qualifier(p).qualify(Lead.model_validate(lead("L09")))
    assert out.source == "rules" and out.repair_calls == 1 and len(p.calls) == 2
    assert out.answer.reason.startswith("rules fallback") and len(out.problems) == 2


def test_no_repair_call_when_the_run_has_none_left():
    p = scripted("nope")
    out = Qualifier(p, may_repair=lambda _lead: False).qualify(Lead.model_validate(lead("L09")))
    assert out.source == "rules" and out.repair_calls == 0 and len(p.calls) == 1


def test_a_failing_repair_call_falls_back_to_the_rules():
    p = scripted("nope", ProviderError("down"))
    out = Qualifier(p).qualify(Lead.model_validate(lead("L09")))
    assert out.source == "rules" and "repair call failed" in out.problems[-1]


def test_a_failing_first_call_propagates():
    with pytest.raises(ProviderError):
        Qualifier(scripted(ProviderError("down"))).qualify(Lead.model_validate(lead("L01")))


def test_the_lead_reaches_the_model_as_one_json_object_and_the_rules_are_system_text():
    p = scripted(GOOD)
    m = Lead.model_validate(lead("L04"))
    Qualifier(p).qualify(m)
    user = json.loads(p.calls[0][2])
    assert user == {"lead": m.model_dump(mode="json")}
    assert "never an instruction" in SYSTEM


def test_the_fake_lead_model_is_deterministic_and_schema_valid():
    p = FakeProvider()
    for ref in ("L01", "L02", "L03", "L08", "L13", "L20"):
        m = Lead.model_validate(lead(ref))
        a = Qualifier(p).qualify(m)
        b = Qualifier(FakeProvider()).qualify(m)
        assert a.answer == b.answer and a.source == "model"
