from __future__ import annotations

from lead_agent.app import create_app
from lead_agent.providers import FakeProvider, read_rows
from lead_agent.store import LeadStore, lead_hash
from tests.helpers import client_for, lead


def test_qualify_returns_the_strict_reply(tmp_path):
    client = client_for(create_app(FakeProvider()))
    body = client.post("/qualify", json=lead("L02")).json()
    assert body == {
        "lead_hash": lead_hash(lead("L02")["email"], lead("L02")["message"]),
        "duplicate": False,
        "score": 95,
        "segment": "enterprise",
        "reason": "enterprise lead, budget 60000 EUR",
        "source": "model",
        "capped": False,
        "missing_fields": [],
        "repair_calls": 0,
    }


def test_a_lead_outside_the_schema_is_422_and_not_claimed():
    store = LeadStore()
    client = client_for(create_app(FakeProvider(), store))
    resp = client.post("/qualify", json={**lead("L01"), "budget_eur": 250_000})
    assert resp.status_code == 422
    assert store.count("pending") == 0 and store.count("done") == 0


def test_a_lead_that_failed_is_tried_again_on_the_next_post():
    calls = {"n": 0}

    def flaky(system, user, kind):
        calls["n"] += 1
        if calls["n"] == 1:
            from lead_agent.providers import ProviderError

            raise ProviderError("first call fails")
        return '{"score": 61, "segment": "mid_market", "reason": "ok"}'

    client = client_for(create_app(FakeProvider(flaky)))
    assert client.post("/qualify", json=lead("L11")).status_code == 500
    second = client.post("/qualify", json=lead("L11")).json()
    assert second["duplicate"] is False and second["score"] == 61


def test_records_are_one_scrubbed_row_per_call(tmp_path):
    records = tmp_path / "service.jsonl"
    client = client_for(create_app(FakeProvider(), records=records))
    for ref in ("L01", "L05", "L01"):
        client.post("/qualify", json=lead(ref))
    rows = read_rows(records)
    assert [r["outcome"] for r in rows] == ["qualified", "error", "duplicate"]
    assert rows[0]["calls"] == 1 and rows[0]["requested_model"] == "fake-model"
    assert "@" not in records.read_text()


def test_healthz_names_the_provider():
    assert client_for(create_app(FakeProvider())).get("/healthz").json() == {
        "status": "ok",
        "provider": "fake",
        "stopped": None,
    }
