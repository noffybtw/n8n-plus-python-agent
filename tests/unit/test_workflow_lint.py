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
    "Respond to webhook": "n8n-nodes-base.respondToWebhook",
}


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
    main = WF["connections"]["Qualify lead"]["main"]
    assert [t["node"] for t in main[1]] == ["Row: needs review"]
    assert [t["node"] for t in WF["connections"]["Row: needs review"]["main"][0]] == [
        "Respond to webhook"
    ]
    assert "needs review" in node(WF, "Row: needs review")["parameters"]["jsonBody"]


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
        "Is duplicate",
        "Row: needs review",
        "Row: not qualified",
        "Row: qualified",
    ]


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
