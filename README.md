# n8n-plus-python-agent - a real n8n workflow sends each new lead to a Python service for LLM qualification, logs it to a sheet and prepares a reply draft

## What it does
A sales team gets leads from a web form and loses time sorting them by hand. Here a form post goes to an n8n webhook; n8n asks a small Python service for a score, a segment and a reason, appends a row to a sheet and, for a good lead, writes a reply draft for the sales desk. Everything runs on one machine: the sheet and the mail server are local fakes, and every company, person and address in the data is invented.

## Architecture
```mermaid
flowchart LR
  N1["Lead webhook (Webhook POST /lead-intake)"]
  N2["Qualify lead (HTTP Request to LEAD_SERVICE_URL qualify)"]
  N3{"Is duplicate: duplicate is true"}
  N4{"Score at or above threshold: score >= 60"}
  N5["Draft reply (Send Email)"]
  N6["Row: qualified (HTTP Request to SHEETS_API_URL Leads!A1:append)"]
  N7["Row: not qualified (HTTP Request to SHEETS_API_URL Leads!A1:append)"]
  N8["Row: needs review (HTTP Request to SHEETS_API_URL Leads!A1:append)"]
  N9["Respond to webhook (Respond to Webhook)"]
  N1 --> N2
  N2 --> N3
  N2 -->|error| N8
  N3 -->|true| N9
  N3 -->|false| N4
  N4 -->|true| N5
  N4 -->|false| N7
  N5 --> N6
  N6 --> N9
  N7 --> N9
  N8 --> N9
```
The diagram is generated from the committed n8n export (`python scripts/workflow_mermaid.py`, a test compares it with this block). The Python service behind "Qualify lead" (`lead_agent/app.py`) validates the lead with pydantic, computes `lead_hash` (sha256 of the normalised e-mail and message) and answers `duplicate: true` for a lead it has seen; otherwise it asks the model for score, segment and reason in a strict schema (`lead_agent/qualify.py`), allows one repair call for an invalid answer, and falls back to plain rules when that also fails (`source: "rules"`). The LLM is used only for that one answer. The business rules are code (`lead_agent/rules.py`): a lead without name, company, size or budget gets its score capped below the threshold whatever the message says. The threshold itself is one value in one place, the IF node "Score at or above threshold" of the workflow: a lead qualifies with a score of sixty or more. The rows go to a stand-in for the Google Sheets `values.append` endpoint (`fakes/sheets_api.py`, writes CSV) and the drafts to a standard-library SMTP sink (`fakes/smtp_sink.py`, one `.eml` per draft).

## Key decisions
| Decision | Options considered | Why this one | Trade-off |
|---|---|---|---|
| n8n runs the flow, Python only scores | everything in Python; the LLM node inside n8n | the branching, the sheet and the mail stay visible and editable in n8n; the scoring is code that can be tested offline | two processes to run and keep in step |
| Business rules and the threshold outside the model | ask the model to apply the rules; trust a schema-valid answer | a message that asks for the top score cannot lift a lead without the required fields, and cannot move the threshold or a branch | the rules only know the fields the form has |
| One repair call, then rules | several retries; fail the lead | a format slip costs one extra call; a broken model still gives an answer marked `source: "rules"` | the rules answer is coarser than a model answer |
| Idempotency by `lead_hash` in SQLite, claimed before the model is asked | dedupe in the sheet; no dedupe | the same lead posted twice gives one row and one draft, also when both posts arrive together | the normalisation (case, spacing) decides what counts as "the same" |
| Error output of the service call writes a "needs review" row | let the execution fail | the webhook still answers and nothing is lost silently | a person has to look at those rows |
| Local fakes for Sheets and SMTP | the real Google Sheets node and a mail account | runs without any account, in CI too; the swap is described in docs/SWAP-TO-GOOGLE.md | the Sheets shape is from memory of the public reference, not captured |
| The committed workflow is n8n's own export, sanitized by a script | a hand-written workflow file | what is committed is what n8n really ran; a re-import and re-export gives the same file | the export carries n8n's field set, which can change between n8n versions |

Longer notes: [docs/DECISIONS.md](docs/DECISIONS.md).

## How quality is checked
- Tests: unit (schema, rules, `lead_hash` incl. a hypothesis property, qualify with the fake provider, repair then rules, the call budget), contract (the service, the claude CLI provider against an injected runner and a synthetic envelope, the Sheets fake, the SMTP sink over a real localhost socket), and a lint of the committed workflow export (it parses, has the expected node types, holds no credential data, every HTTP URL comes from an environment value, no instance id, version id, timestamp or host path); run with `pytest`: 124 [R1] tests passed on a fresh clone of the code commit, one skipped (the pin of the raw demo files, which come with the results commit)
- Bad samples (tests/bad_samples/README.md): a lead whose message tells the model to ignore its instructions and give the top score, with the required fields missing, is not qualified, even though the fake model obeys it; the service failing on a lead makes the workflow write a "needs review" row and still answer the webhook; the same lead posted twice gives one row and one draft. At service level 4/4 [R2] bad-sample tests passed; all three are also checked through the real n8n by `scripts/n8n_local.sh` (table: results/20261218-n8n/bad-samples.md)
- Real n8n: `scripts/n8n_local.sh` starts n8n 2.49.9 on 127.0.0.1, imports the committed export with the n8n CLI, posts the leads to the real webhook and checks the sheet rows, the drafts, the "needs review" row and the duplicate from the files the run leaves (`scripts/check_run.py`). With the fake provider, twenty leads and one lead posted again: 12/12 [R3] checks passed, 21/21 [R4] posts answered, 20 [R5] rows, 11 [R6] drafts, 1 [R7] "needs review" row; the CI smoke steps run locally: 9/9 [R9] checks. Sanitized execution records of that run: docs/evidence/executions.json
- Eval: twenty synthetic leads with gold segment and gold `qualified` (data/leads.jsonl, labels written by hand); live numbers: part two, not run yet
- Cost and latency: no live run yet. With the fake provider the median end-to-end time per lead through the real n8n, webhook in to response out, was 290 [R8] ms (n8n, the service and the fakes on one host, no model call)
- CI: GitHub Actions, job `test` (lint, tests, offline, no secrets) and job `n8n-smoke` (the same `scripts/n8n_local.sh` with the fake provider on the runner)

## Failure modes and limits
- Nothing ran live yet: every model answer so far comes from a deterministic fake that scores from the structured fields (with four scripted behaviours for the bad samples and the repair path), so the offline runs prove the plumbing, not the quality of a model's judgement.
- Google Sheets and SMTP are local fakes. The Sheets request and response shape is from the public Sheets API reference as remembered by the builder, not captured and not checked against Google; nothing was sent to a real mailbox. docs/SWAP-TO-GOOGLE.md describes the swap; it was not run.
- The gold labels of the twenty leads are the author's judgement; twenty leads, English only, one form shape.
- The claude-cli provider was tested only against an injected runner and a synthetic envelope; the CLI adds its own system prompt, so cost per call is higher than a bare API call.
- n8n was run from a local install (Node 24, n8n 2.49.9) in this build; the CI job downloads the same n8n version with npx, which was not run on a GitHub runner from this build. No canvas screenshot: the diagram is generated from the export.
- The workflow reads its service URLs from environment values, which n8n 2.x blocks in expressions unless `N8N_BLOCK_ENV_ACCESS_IN_NODE=false`; `scripts/n8n_local.sh` sets that switch for its own local n8n only.
- The duplicate check normalises case, Unicode form and spacing of e-mail and message; a lead that rewords its message is a new lead.
- One process and SQLite; no load beyond the few parallel posts of the tests.
- The company and person names are invented; they were checked against the builder's own knowledge only, not on the web.
- The end-to-end time is from one run on one host with the fake provider: it shows n8n's own overhead, not the time a model call adds.
- Tests ran on Linux with Python 3.12 only.

## Run it
`pip install -e . && python -m lead_agent demo` (offline, fake provider, no n8n: the service over the twenty leads, decisions by the workflow threshold, prints where the output went). With Node 24 and n8n installed: `bash scripts/n8n_local.sh` (real n8n on 127.0.0.1, fake provider, prints one PASS or FAIL line per check). Live qualification through the Claude Code CLI: [docs/LIVE.md](docs/LIVE.md) (part two, not run yet).

## Stack
- fastapi - the lead service and the Sheets fake
- uvicorn - serves both on 127.0.0.1 for n8n
- pydantic - strict schemas for the lead and the model answer
- httpx - the in-process test client
- sqlite3, socketserver, email - Python standard library: the `lead_hash` store, the SMTP sink, reading the drafts
- n8n 2.49.9 on Node 24 - the workflow engine (a tool, not a Python dependency)
- pytest, pytest-socket, hypothesis, ruff - dev only (tests offline by force, the hash property, lint and format)

## How this was built
Designed and reviewed by Yaroslav Kostyk; code written with Claude Code agents under review (see commit trailers).

## License
MIT
