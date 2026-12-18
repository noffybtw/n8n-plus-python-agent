# n8n-plus-python-agent - a real n8n workflow sends each new lead to a Python service for LLM qualification, logs it to a sheet and prepares a reply draft

## What it does
A sales team gets leads from a web form and loses time sorting them by hand. Here a form post goes to an n8n webhook; n8n asks a small Python service for a score, a segment and a reason, appends a row to a sheet and then, for a good lead, writes a reply draft for the sales desk. Everything runs on one machine: the sheet and the mail server are local fakes, and every company, person and address in the data is invented.

## Architecture
```mermaid
flowchart LR
  N1["Lead webhook (Webhook POST /lead-intake)"]
  N2["Qualify lead (HTTP Request to LEAD_SERVICE_URL qualify)"]
  N3{"Is duplicate: duplicate is true"}
  N4{"Score at or above threshold: score >= 60"}
  N5["Row: qualified (HTTP Request to SHEETS_API_URL Leads!A1:append)"]
  N6["Draft reply (Send Email)"]
  N7["Row: not qualified (HTTP Request to SHEETS_API_URL Leads!A1:append)"]
  N8{"Run stopped by the service: error names 'run stopped' is true"}
  N9["Row: needs review (HTTP Request to SHEETS_API_URL Leads!A1:append)"]
  N10["Release lead (HTTP Request to LEAD_SERVICE_URL release)"]
  N11["Record draft failure (HTTP Request to LEAD_SERVICE_URL draft-failed)"]
  N12["Respond to webhook (Respond to Webhook, 200)"]
  N13["Respond: run stopped (Respond to Webhook, 503)"]
  N14["Respond: row not written (Respond to Webhook, 503)"]
  N15["Respond: draft failed (Respond to Webhook, 502)"]
  N1 --> N2
  N2 --> N3
  N2 -->|error| N8
  N3 -->|true| N12
  N3 -->|false| N4
  N4 -->|true| N5
  N4 -->|false| N7
  N5 --> N6
  N5 -->|error| N10
  N6 --> N12
  N6 -->|error| N11
  N7 --> N12
  N7 -->|error| N10
  N8 -->|true| N13
  N8 -->|false| N9
  N9 --> N12
  N9 -->|error| N14
  N10 --> N14
  N11 --> N15
```
The diagram is generated from the committed n8n export (`python scripts/workflow_mermaid.py`, a test compares it with this block). The Python service behind "Qualify lead" (`lead_agent/app.py`) validates the lead with pydantic, computes `lead_hash` (sha256 of the normalised e-mail and message) and answers `duplicate: true` for a lead it has seen; otherwise it asks the model for score, segment and reason in a strict schema (`lead_agent/qualify.py`), allows one repair call for an invalid answer, and falls back to plain rules when that also fails (`source: "rules"`). The LLM is used only for that one answer. The business rules are code (`lead_agent/rules.py`): a lead without name, company, size or budget gets its score capped below the threshold whatever the message says. The threshold itself is one value in one place, the IF node "Score at or above threshold" of the workflow: a lead qualifies with a score of sixty or more. The rows go to a stand-in for the Google Sheets `values.append` endpoint (`fakes/sheets_api.py`, writes CSV) and the drafts to a standard-library SMTP sink (`fakes/smtp_sink.py`, one `.eml` per draft). The row is written before the draft. Every sheet write and the draft have an error output: a row that cannot be written makes n8n tell the service to release the lead (`POST /release`: the stored answer stays) and answer the webhook with status `503`, and a re-post of that lead takes the stored answer, with no new model call, and writes its row; a draft that fails after its row makes n8n tell the service (`POST /draft-failed`) and answer with status `502` "row written, draft failed", and a re-post stays a duplicate, so no second row. When the service stops the run (the CLI is down or its login expired, or the call cap is reached) it answers that lead and every later one with status `503` at once, with no counted start; n8n passes it on without a row, and the poster stops there and says why.

## Key decisions
| Decision | Options considered | Why this one | Trade-off |
|---|---|---|---|
| n8n runs the flow, Python only scores | everything in Python; the LLM node inside n8n | the branching, the sheet and the mail stay visible and editable in n8n; the scoring is code that can be tested offline | two processes to run and keep in step |
| Business rules and the threshold outside the model | ask the model to apply the rules; trust a schema-valid answer | a message that asks for the top score cannot lift a lead without the required fields, and cannot move the threshold or a branch | the rules only know the fields the form has |
| One repair call, then rules | several retries; fail the lead | a format slip costs one extra call; a broken model still gives an answer marked `source: "rules"` | the rules answer is coarser than a model answer |
| Idempotency by `lead_hash` in SQLite, claimed before the model is asked | dedupe in the sheet; no dedupe | the same lead posted twice gives one row and one draft, also when both posts arrive together | the normalisation (case, spacing) decides what counts as "the same" |
| Every first post of a lead ends in exactly one of: one sheet row with its status (qualified, not qualified, needs review), or an error answer (status `502` or `503`) after which a re-post of the same lead is processed again and writes its row (from the stored answer when there is one) | let a failed node fail the execution | no lead exists only in the service log and no draft goes out without a row; the SMTP-down and Sheets-down runs of `scripts/n8n_local.sh` check it | a lead answered with an error status needs a re-post, and a "needs review" row needs a person |
| Local fakes for Sheets and SMTP | the real Google Sheets node and a mail account | runs without any account, in CI too; the swap is described in docs/SWAP-TO-GOOGLE.md | the Sheets shape is from memory of the public reference, not captured |
| The committed workflow is n8n's own export, sanitized by a script | a hand-written workflow file | what is committed is what n8n really ran; a re-import and re-export gives the same file | the export carries n8n's field set, which can change between n8n versions |

Longer notes: [docs/DECISIONS.md](docs/DECISIONS.md).

## How quality is checked
- Tests: unit (schema, rules, `lead_hash` incl. a hypothesis property, qualify with the fake provider, repair then rules, the call budget), contract (the service, the claude CLI provider against an injected runner and a synthetic envelope, the Sheets fake, the SMTP sink over a real localhost socket), and a lint of the committed workflow export (it parses, has the expected node types, holds no credential data, every HTTP URL comes from an environment value, no instance id, version id, timestamp or host path); run with `pytest`: 173 [R38] tests passed on a fresh clone of the live-import commit, none skipped (169 [R1] on the code commit)
- Bad samples (tests/bad_samples/README.md): a lead whose message tells the model to ignore its instructions and give the top score, with the required fields missing, is not qualified, even though the fake model obeys it; the service failing on a lead makes the workflow write a "needs review" row and still answer the webhook; the same lead posted twice gives one row and one draft. At service level 4/4 [R2] bad-sample tests passed; all three are also checked through the real n8n by `scripts/n8n_local.sh` (table: results/20261218-n8n/bad-samples.md)
- Real n8n: `scripts/n8n_local.sh` starts n8n 2.49.9 on 127.0.0.1, imports the committed export with the n8n CLI, posts the leads to the real webhook and checks the sheet rows, the drafts, the "needs review" row and the duplicate from the files the run leaves (`scripts/check_run.py`). With the fake provider, twenty leads and one lead posted again: 13/13 [R3] checks passed, 21/21 [R4] posts answered, 20 [R5] rows, 11 [R6] drafts, 1 [R7] "needs review" row; the CI smoke steps run locally: 10/10 [R9] checks. With the SMTP sink down 11/11 [R10] checks passed and with the Sheets fake down until the poster stopped 12/12 [R11], each including the check that no lead is lost. Sanitized execution records of that run: docs/evidence/executions.json
- Eval: twenty synthetic leads with gold segment and gold `qualified` (data/leads.jsonl, labels written by hand); live: two runs on 2026-12-18 (docs/LIVE.md, raw files in results/live), one per prompt version, the twenty leads through the real n8n and the Claude Code CLI 2.1.318 with `claude-sonnet-5-5` under a subscription. First run, prompt v1: 20/20 [R12] leads answered, 13/20 [R13] first answers valid, the others answered from a repair call (4 [R15] leads) or by the rules (3 [R16] leads), 5/5 [R17] repair calls, 25/25 [R20] counted calls of the cap, agreement with the hand labels 19/20 [R18] on `qualified` and 19/20 [R19] on the segment. Second run, prompt v2 (the model no longer sees `ref`; the prompt asks for exactly three keys, the object once and nothing after it; parsing unchanged): 20/20 [R25] leads answered, 18/20 [R26] first answers valid, 2 [R28] leads answered from a repair call and 0 [R29] by the rules, 2/5 [R30] repair calls, 22/25 [R33] counted calls, 18/20 [R31] on `qualified` and 19/20 [R32] on the segment. Honest reading: twenty synthetic leads written for this repo with hand labels; one run per prompt version, one model, no repeat, no spread; agreement with hand labels on clean synthetic leads is not accuracy on real leads. The first run showed that strict parsing plus one repair plus the rules kept every lead answered and written even when many first answers broke the format. The second run shows what the prompt change did: more first answers valid, fewer repairs and no rules answer, but no better agreement with the hand labels (`qualified` one lead lower, the segment equal), and two first answers still broke the format; one run each cannot separate the prompt's effect from the model's run-to-run variation
- Cost and latency, live: first run 0.10577 [R21] USD in total and 0.005288 [R22] USD per lead, end-to-end time per lead (webhook in to response out, same host, a model call inside) mean 5456 [R23] ms and median 4626 [R24] ms; second run 0.090356 [R34] USD in total and 0.004518 [R35] USD per lead, mean 4671 [R36] ms and median 4100 [R37] ms. The cost is the API-equivalent cost reported by the Claude Code CLI; runs were made under a subscription, so it is not money paid, and the CLI adds its own system prompt, so a bare API call would cost less. One run per prompt version, no repeat: the difference between the two runs is not separated from run-to-run variation. With the fake provider the median end-to-end time per lead through the real n8n, webhook in to response out, was 218 [R8] ms (n8n, the service and the fakes on one host, no model call)
- CI: GitHub Actions, job `test` (lint, tests, offline, no secrets) and job `n8n-smoke` (the same `scripts/n8n_local.sh` with the fake provider on the runner)

## Failure modes and limits
- Live runs: two, on 2026-12-18, of the same twenty synthetic leads (English, one form shape, clear text, labels by the author's judgement), one per prompt version, one model, no repeat, no spread; they show that the live chain works and what each prompt did on clean leads, not accuracy on messy real ones, and a repeat could differ. The first run used up its repair calls (5/5 [R17]) before the last two leads and sent them to the rules without a repair; the second run used 2/5 [R30] and sent none to the rules; both runs used the same Sheets and SMTP fakes. The stop rule did not fire in either run: it ran only against injected runners and a fake script. Every other model answer in this repo, the offline runs, comes from a deterministic fake that scores from the structured fields (with four scripted behaviours for the bad samples and the repair path), so those runs prove the plumbing, not the quality of a model's judgement.
- Live files: the cost values with float noise in `results/live/run-1/start-1/service.jsonl` (fourteen tokens, seven distinct values) and `results/live/run-2/start-1/service.jsonl` (eight tokens, four distinct values) were written with six decimals at import, because a digit run that long matches the privacy gate's phone-number check; the summaries do not change by it (a test regenerates them). Only the files of docs/LIVE.md were imported: n8n's own logs, the execution records, the drafts (random Message-IDs) and the lead store were left out (`results/live/run-log.txt` says why). The cost and time figures are the CLI's and the poster's own, not checked against anything else.
- Google Sheets and SMTP are local fakes. The Sheets request and response shape is from the public Sheets API reference as remembered by the builder, not captured and not checked against Google; nothing was sent to a real mailbox. docs/SWAP-TO-GOOGLE.md describes the swap; it was not run.
- The gold labels of the twenty leads are the author's judgement; twenty leads, English only, one form shape.
- The claude-cli provider's tests use an injected runner and a synthetic envelope; it ran live only in the two runs above. The CLI adds its own system prompt, so cost per call is higher than a bare API call.
- n8n was run from a local install (Node 24, n8n 2.49.9) in this build. CI has never run on a GitHub runner: the CI job downloads the same n8n version with npx, and npx resolves n8n's dependency tree from npm at run time (pinned n8n, unlocked dependencies); the SHAs of the pinned GitHub actions were not re-resolved for this build. No canvas screenshot: the diagram is generated from the export.
- `scripts/n8n_local.sh` needs Node 24 first on PATH and stops with exit code four and one line otherwise; with the host's older Node the n8n import step failed in this build. It refuses an output directory that is not empty (exit code two), so a second run never appends to old rows.
- The workflow reads its service URLs from environment values, which n8n 2.x blocks in expressions unless `N8N_BLOCK_ENV_ACCESS_IN_NODE=false`; `scripts/n8n_local.sh` sets that switch for its own local n8n only, so `$env` is open there. That is why every n8n command starts with `env -i` and an explicit list (PATH, HOME, TMPDIR, the N8N settings, LEAD_SERVICE_URL, SHEETS_API_URL, SHEET_ID): an expression can read those and nothing else, no token and no key.
- One lead gets one deadline in the service, shorter than the timeout of the "Qualify lead" node read from the export: no CLI start, retry or repair that could not finish before it is made, and after it the lead is answered with status `500` ("needs review"). A slow model can therefore turn a lead into "needs review" that a longer wait would have answered.
- If the service itself is down when n8n reports a failed row, the release is lost and a re-post of that lead is a duplicate; the webhook still answers with status `503`.
- The duplicate check normalises case, Unicode form, invisible format characters (zero-width space, soft hyphen) and spacing of e-mail and message; a lead that rewords its message is a new lead.
- One process and SQLite; no load beyond the few parallel posts of the tests.
- The company and person names are invented; they were checked against the builder's own knowledge only, not on the web.
- The end-to-end time is from one run on one host with the fake provider: it shows n8n's own overhead, not the time a model call adds.
- Tests ran on Linux with Python 3.12 only.

## Run it
`pip install -e . && python -m lead_agent demo` (offline, fake provider, no n8n: the service over the twenty leads, decisions by the workflow threshold, prints where the output went). With Node 24 and n8n installed: `bash scripts/n8n_local.sh` (real n8n on 127.0.0.1, fake provider, prints one PASS or FAIL line per check; `FAULT=smtp-down` or `FAULT=sheets-down` runs the same leads with the SMTP sink or the Sheets fake down and checks that no lead is lost; the exit codes are listed at the top of the script). The poster `python -m lead_agent post` exits with code three when it stopped after a status `503`. Live qualification through the Claude Code CLI: [docs/LIVE.md](docs/LIVE.md) (the two live runs and their numbers are under How quality is checked).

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
