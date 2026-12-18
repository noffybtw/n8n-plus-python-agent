# Decisions

Longer notes behind the README decision table, and the places where this repo differs from the shared portfolio conventions.

## Values that live in one place
- Qualification threshold: 60. It is the `rightValue` of the IF node "Score at or above threshold" in `workflows/lead-qualification.json` and nowhere else; the service never compares a score with it. `python -m lead_agent threshold` prints it from the export, the report reads it from there, and a test checks that the README diagram, the README prose and this line agree with the export.
- Missing-fields cap: 30 (`lead_agent/rules.py`). A lead without name, company, size or budget gets at most this score. A test checks that the cap stays below the threshold of the export.
- Live-call cap: 25 counted CLI starts (`lead_agent/providers/budget.py`, docs/LIVE.md): twenty qualification calls and up to five repair calls; retries count too.

## Why the model does not decide the rules
The lead goes to the model as one JSON object, after fixed system text that calls it data. Even so a model can follow an instruction inside the message, so nothing it says can reach a rule: the cap is applied after the answer, the threshold sits in the workflow, and the branch is chosen by n8n from the capped number. The fake provider deliberately obeys a message that asks for the top score, so the bad-sample test proves the cap holds against an obeying model, not against a model that ignores the request.

## Repair, rules and errors
- The first answer must parse into exactly three keys (`score` 0 to 100, `segment` from a fixed enum, `reason` up to 240 characters); fenced JSON is accepted, anything else is a problem list.
- An invalid answer gets one repair call with the problems listed; if that answer is also invalid, or the repair call itself fails, the rules answer (`rules_fallback`: budget and size only, the message text is not read) with `source: "rules"`.
- A failure of the first call (provider error, cap reached, CLI down) answers 500 with only the error class in the body; the workflow's error output writes a "needs review" row and still answers the webhook. The claim on the `lead_hash` is marked failed, so the next post of that lead is tried again instead of being a duplicate.

## Idempotency
`lead_hash` = sha256 of the e-mail (trimmed, case-folded) and the message (NFKC, case-folded, whitespace collapsed). The service claims the hash with `INSERT OR IGNORE` before the model is asked, so two posts of the same lead at the same moment give one qualification. The stored field is called `lead_hash`, not `key`: a field named like a secret trips secret scanners.

## n8n facts this repo relies on (read in the installed n8n 2.49.9 package, not from memory)
- `n8n import:credentials --input <file>` takes a JSON array; the `data` object of each credential is encrypted with the instance key at import. `scripts/n8n_local.sh` writes that file at run time with fake values (127.0.0.1, the sink's port, no user, no password); the export holds only the credential's invented id and name.
- `n8n import:workflow --input <file>` deactivates imported workflows (default `--activeState false`); `n8n publish:workflow --id <id>` activates the current version (2.x replaces `update:workflow --active`). With the default publication service the change applies after start, so the script waits until a GET on the POST-only webhook answers "not registered for GET requests" (that GET starts no execution) and sets `N8N_WORKFLOW_PUBLICATION_OUTBOX_POLL_INTERVAL_MS=1000`.
- `/healthz/readiness` turns 200 before the published workflows are activated; the script waits for it and for the start log line "Editor is now accessible".
- n8n 2.x blocks `$env` in expressions unless `N8N_BLOCK_ENV_ACCESS_IN_NODE=false`; every HTTP URL of the workflow is `{{ $env.LEAD_SERVICE_URL }}` or `{{ $env.SHEETS_API_URL }}`, so the script sets that switch for its local n8n.
- n8n listens on `N8N_LISTEN_ADDRESS=127.0.0.1`, `N8N_PORT` and the task-runner broker on `N8N_RUNNERS_BROKER_PORT`, all picked free at run time; diagnostics, version notifications, templates, personalization, banners and the public API are switched off.
- The Send Email node (v2.1) appends an attribution link with the instance id unless `appendAttribution` is false; the workflow sets it to false.
- Executions are read from the SQLite file (`execution_entity`, `execution_data` with the run data in the `flatted` format), read-only, after n8n has stopped: no UI login and no API key are needed.

## Deviations from the shared conventions
- Flat layout (`lead_agent/`, `fakes/` at the top) instead of `src/<package>/`: the two fakes are run as `python -m fakes.sheets_api` and `python -m fakes.smtp_sink` next to the service, from a plain checkout.
- No docker-compose.yml, although the plan card named one: Docker was not available on the build host, and nothing untested goes into the repo. The CI job `n8n-smoke` runs the same `scripts/n8n_local.sh` instead.
- No `actions/setup-node` in CI: a full commit SHA for it was not resolved for this build (no network). The job downloads the official Node 24.24.0 tarball and checks it against its published SHA-256 before use; switching to a pinned `actions/setup-node` is a one-step change.
- No replay provider: the offline numbers come from the scripted fake.
- No canvas screenshot: the diagram is generated from the export and pinned by a test.
- pytest runs with `--disable-socket --allow-unix-socket`: the in-process test client needs a Unix socket pair; the SMTP sink and poster tests open sockets to 127.0.0.1 only (`allow_hosts` on those tests). The Unix-socket permission is not limited to one path, and child processes started by tests are not guarded.

## Dependencies
- fastapi: the lead service and the Sheets fake.
- uvicorn: serves both on 127.0.0.1 so n8n can call them.
- pydantic: strict schemas (the lead, the model answer).
- httpx: the in-process test client used by the demo and the tests.
