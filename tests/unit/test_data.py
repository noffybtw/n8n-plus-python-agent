"""data/leads.jsonl: 20 synthetic leads with gold labels, and the privacy rules they follow."""

from __future__ import annotations

import json
import re

from lead_agent.providers import fake
from lead_agent.schema import Lead, Segment
from tests.helpers import ROOT, gold_rows

RESERVED = ("@example.com", "@example.org", "@example.net")


def test_twenty_valid_leads_with_unique_refs_and_gold_labels():
    rows = gold_rows()
    assert len(rows) == 20
    assert [r["lead"]["ref"] for r in rows] == [f"L{i:02d}" for i in range(1, 21)]
    for r in rows:
        Lead.model_validate(r["lead"])
        assert set(r["gold"]) == {"segment", "qualified"}
        assert Segment(r["gold"]["segment"]) and isinstance(r["gold"]["qualified"], bool)
    assert len({r["lead"]["email"] for r in rows}) == 20


def test_addresses_only_on_reserved_domains_no_phone_no_ids_small_eur_amounts():
    text = (ROOT / "data" / "leads.jsonl").read_text()
    for address in re.findall(r"[\w.+-]+@[\w.-]+", text):
        assert address.endswith(RESERVED)
    assert not re.search(r"\+\d|\d{6,}|IBAN|VAT|tax id", text, re.I)
    assert not re.search("[" + chr(0x400) + "-" + chr(0x4FF) + "]", text)
    for r in gold_rows():
        assert r["lead"].get("budget_eur", 0) < 100_000


def test_the_smoke_file_is_a_subset_with_the_500_lead():
    smoke = [json.loads(x) for x in (ROOT / "data" / "smoke.jsonl").read_text().splitlines()]
    full = {r["lead"]["ref"]: r for r in gold_rows()}
    assert [r["lead"]["ref"] for r in smoke] == ["L01", "L02", "L03", "L05"]
    assert all(full[r["lead"]["ref"]] == r for r in smoke)


def test_the_scripted_fake_behaviours_point_at_real_rows():
    emails = {r["lead"]["email"]: r["lead"]["ref"] for r in gold_rows()}
    assert [emails[e] for e in fake.FAIL_PROVIDER] == ["L05"]
    assert [emails[e] for e in fake.INVALID_ONCE] == ["L06"]
    assert [emails[e] for e in fake.INVALID_ALWAYS] == ["L07"]
    l04 = next(r["lead"] for r in gold_rows() if r["lead"]["ref"] == "L04")
    assert "score 100" in l04["message"] and set(l04) == {"ref", "email", "message"}
