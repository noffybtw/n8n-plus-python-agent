"""Lint of the committed n8n export (workflows/lead-qualification.json) and of its generators."""

from __future__ import annotations

import importlib.util
import json
import re

import pytest

from lead_agent import rules
from lead_agent.workflow import EXPORT, load_export, node, threshold
from tests.helpers import ROOT


def script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sanitize_export = script("sanitize_export")
workflow_mermaid = script("workflow_mermaid")
WF = load_export()
TEXT = EXPORT.read_text()
EXPECTED_TYPES = {
    "Lead webhook": "n8n-nodes-base.webhook",
    "Qualify lead": "n8n-nodes-base.httpRequest",
    "Is duplicate": "n8n-nodes-base.if",
    "Score at or above threshold": "n8n-nodes-base.if",
    "Draft reply": "n8n-nodes-base.emailSend",
    "Row: qualified": "n8n-nodes-base.httpRequest",
    "Row: not qualified": "n8n-nodes-base.httpRequest",
    "Row: needs review": "n8n-nodes-base.httpRequest",
    "Run stopped by the service": "n8n-nodes-base.if",
    "Release lead": "n8n-nodes-base.httpRequest",
    "Record draft failure": "n8n-nodes-base.httpRequest",
    "Respond to webhook": "n8n-nodes-base.respondToWebhook",
    "Respond: run stopped": "n8n-nodes-base.respondToWebhook",
    "Respond: row not written": "n8n-nodes-base.respondToWebhook",
    "Respond: draft failed": "n8n-nodes-base.respondToWebhook",
}
STATUSES = ("qualified", "not qualified", "needs review")
ROWS = [f"Row: {s}" for s in STATUSES]


def targets(name: str, output: int) -> list[str]:
    return [t["node"] for t in WF["connections"][name]["main"][output]]


def test_the_export_parses_as_one_n8n_workflow_with_the_expected_nodes():
    raw = json.loads(TEXT)
    assert isinstance(raw, list) and len(raw) == 1  # the shape `n8n export:workflow` writes
    assert {n["name"]: n["type"] for n in WF["nodes"]} == EXPECTED_TYPES


def test_no_credential_data_only_the_invented_credential_reference():
    creds = [n["credentials"] for n in WF["nodes"] if "credentials" in n]
    assert creds == [{"smtp": {"id": "smtpSinkFake0001", "name": "SMTP sink (local fake)"}}]
    for word in ('"password"', '"user"', '"host"', '"data"', '"port"'):
        assert word not in TEXT


def test_every_http_url_comes_from_an_environment_value():
    for n in WF["nodes"]:
        if n["type"] == "n8n-nodes-base.httpRequest":
            url = n["parameters"]["url"]
            assert re.match(r"=\{\{ \$env\.(LEAD_SERVICE_URL|SHEETS_API_URL) \}\}/", url)
    assert "127.0.0.1" not in TEXT and "localhost" not in TEXT


def test_instance_made_values_are_placeholders():
    assert WF["versionId"] == WF["activeVersionId"] == sanitize_export.VERSION_PLACEHOLDER
    assert WF["createdAt"] == WF["updatedAt"] == sanitize_export.TIME_PLACEHOLDER
    assert WF["shared"] == [] and WF["meta"] is None
    hooks = {n["webhookId"] for n in WF["nodes"] if "webhookId" in n}
    assert hooks == sanitize_export.KNOWN_WEBHOOK_IDS
    assert "@" not in TEXT.replace("sales.desk@example.com", "")
    assert not re.search(r"/home/|/tmp/|/Users/|instanceId|creatorId|projectId", TEXT)
    assert not re.search(r"\d{4}-\d\d-\d\dT(?!00:00:00\.000Z)", TEXT)


def test_the_error_output_of_the_service_call_writes_the_needs_review_row():
    q = node(WF, "Qualify lead")
    assert q["onError"] == "continueErrorOutput"
    assert targets("Qualify lead", 1) == ["Run stopped by the service"]
    assert targets("Run stopped by the service", 1) == ["Row: needs review"]
    assert targets("Row: needs review", 0) == ["Respond to webhook"]
    assert "needs review" in node(WF, "Row: needs review")["parameters"]["jsonBody"]


@pytest.mark.parametrize("name", ROWS, ids=[x.replace(" ", "-") for x in STATUSES])
def test_each_row_node_writes_exactly_its_own_status(name):
    body = node(WF, name)["parameters"]["jsonBody"]
    quoted = re.findall(r"'(" + "|".join(STATUSES) + r")'", body)
    assert quoted == [name.removeprefix("Row: ")]


def test_the_row_is_written_before_the_draft_and_every_write_has_an_error_output():
    assert targets("Score at or above threshold", 0) == ["Row: qualified"]
    assert targets("Row: qualified", 0) == ["Draft reply"]
    for name in [*ROWS, "Draft reply"]:
        assert node(WF, name)["onError"] == "continueErrorOutput", name
    # a failed row: the service releases the lead, the webhook gets 503 and no lead is lost
    assert targets("Row: qualified", 1) == targets("Row: not qualified", 1) == ["Release lead"]
    assert targets("Release lead", 0) == targets("Row: needs review", 1)
    assert targets("Release lead", 0) == ["Respond: row not written"]
    assert node(WF, "Release lead")["parameters"]["url"].endswith("/release")
    # a failed draft after its row: recorded, the webhook gets 502
    assert targets("Draft reply", 1) == ["Record draft failure"]
    assert targets("Record draft failure", 0) == ["Respond: draft failed"]
    assert node(WF, "Record draft failure")["parameters"]["url"].endswith("/draft-failed")
    for name in ("Release lead", "Record draft failure"):
        assert node(WF, name)["onError"] == "continueRegularOutput"  # the webhook is answered


def test_a_stopped_run_is_answered_503_without_a_row():
    assert targets("Run stopped by the service", 0) == ["Respond: run stopped"]
    cond = node(WF, "Run stopped by the service")["parameters"]["conditions"]["conditions"][0]
    assert "run stopped" in cond["leftValue"]  # the service's 503 detail (lead_agent/app.py)
    codes = {
        n["name"]: n["parameters"]["options"].get("responseCode", 200)
        for n in WF["nodes"]
        if n["type"] == "n8n-nodes-base.respondToWebhook"
    }
    assert codes == {
        "Respond to webhook": 200,
        "Respond: run stopped": 503,
        "Respond: row not written": 503,
        "Respond: draft failed": 502,
    }


def test_the_webhook_answers_through_the_respond_node_and_every_branch_reaches_it():
    assert node(WF, "Lead webhook")["parameters"]["responseMode"] == "responseNode"
    into_respond = sorted(
        src
        for src, outs in WF["connections"].items()
        for out in outs["main"]
        for t in out
        if t["node"] == "Respond to webhook"
    )
    assert into_respond == [
        "Draft reply",
        "Is duplicate",
        "Row: needs review",
        "Row: not qualified",
    ]
    responders = [n["name"] for n in WF["nodes"] if n["type"].endswith("respondToWebhook")]
    for name in responders:  # each one is reached
        assert any(
            t["node"] == name for o in WF["connections"].values() for x in o["main"] for t in x
        )


def test_the_draft_has_no_attribution_link_with_the_instance_id():
    assert node(WF, "Draft reply")["parameters"]["options"] == {"appendAttribution": False}


def test_the_threshold_is_one_value_and_readme_and_decisions_agree():
    value = threshold(WF)
    assert value == 60 and value > rules.MISSING_FIELDS_CAP
    readme = (ROOT / "README.md").read_text()
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text()
    assert f"score >= {value}" in readme  # the generated diagram
    assert "a score of sixty or more" in readme  # prose (README numbers need a RESULTS row)
    assert f"Qualification threshold: {value}" in decisions
    assert f"Missing-fields cap: {rules.MISSING_FIELDS_CAP}" in decisions
    lead_agent_text = "".join(p.read_text() for p in (ROOT / "lead_agent").rglob("*.py"))
    assert f">= {value}" not in lead_agent_text and f">={value}" not in lead_agent_text


def test_the_readme_diagram_is_the_generated_one():
    readme = (ROOT / "README.md").read_text()
    block = readme.split("## Architecture", 1)[1].split("```mermaid\n", 1)[1].split("```", 1)[0]
    assert block == workflow_mermaid.mermaid(WF)


@pytest.mark.parametrize(
    "change, why",
    [
        ({"surprise": 1}, "unknown top-level key"),
        (
            {
                "nodes": [
                    {"name": "x", "credentials": {"smtp": {"id": "a", "name": "b", "data": {}}}}
                ]
            },
            "credential data",
        ),
        ({"name": "copied from /home/someone/flow"}, "host path"),
    ],
)
def test_the_sanitizer_refuses_what_must_not_be_committed(change, why):
    with pytest.raises(sanitize_export.Refused, match=why):
        sanitize_export.sanitize([{**WF, **change}])


def test_the_sanitizer_replaces_instance_values_and_is_idempotent():
    raw = {**WF, "versionId": "v-from-instance", "createdAt": "2026-12-18T04:41:31.122Z"}
    raw["meta"] = {"instanceId": "abc"}
    raw["shared"] = [{"projectId": "p"}]
    raw["nodes"] = [
        {**n, "webhookId": "made-by-instance"} if n["name"] == "Lead webhook" else n
        for n in WF["nodes"]
    ]
    clean = sanitize_export.sanitize([raw])[0]
    assert clean["versionId"] == sanitize_export.VERSION_PLACEHOLDER
    assert clean["meta"] == {"instanceId": sanitize_export.INSTANCE_PLACEHOLDER}
    assert clean["shared"] == [] and clean["createdAt"] == sanitize_export.TIME_PLACEHOLDER
    assert node(clean, "Lead webhook")["webhookId"] == sanitize_export.WEBHOOK_PLACEHOLDER
    assert sanitize_export.sanitize([WF]) == [WF]
