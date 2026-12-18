# Live qualification run (part two, not run yet)

What it will measure: the twenty leads of data/leads.jsonl through the real local n8n and the lead service with
the claude-cli provider (`claude-sonnet-5-5` through the Claude Code CLI under a subscription), against the gold
labels written by hand. One qualification call per lead; an answer that does not fit the schema gets one repair
call while repairs are left (at most five repair starts in the run, counted from the `repair` and `retry:repair`
lines of the counter file; the counter refuses a sixth one under its lock). Every CLI start, retries included, is
counted in one counter file under a file lock, with a hard cap of twenty-five; call twenty-six is refused before it
starts.

## Commands (from a fresh clone of the reviewed commit; the integrator's run_live.sh runs exactly these)
```bash
pip install -e .
# R = one fixed results directory outside the clone; the counter lives there, never in the clone
PROVIDER=claude-cli CALLS="$R/calls.jsonl" CAP=25 MAX_REPAIRS=5 EXPECT=any REPEAT=L01 DB="$R/leads.sqlite3" \
  bash scripts/n8n_local.sh "$R/start-1"
python -m lead_agent report --records "$R"/start-*/service.jsonl \
  --responses "$R"/start-*/responses.jsonl --calls "$R/calls.jsonl" --out "$R"
```
A second start (RESUME) uses the same `$R/calls.jsonl` and `$R/leads.sqlite3` and posts only the leads whose row is
not written (`python -m lead_agent remaining --records "$R"/start-*/service.jsonl --out <file>`, passed as `LEADS`:
never answered, answered with an error, stopped, or released because their row failed; a released lead is answered
from its stored result, with no new call), with `REPEAT=` empty (the repeated lead was posted in the first start).
The cap and the repair limit are read from the same counter file, so a restart can never open a new budget. Never
point a restart at a new counter file.

The CLI command line of each call (flags confirmed in wave 0):
`claude -p --output-format json --tools "" --strict-mcp-config --mcp-config '{"mcpServers":{}}' --restricted
--safe-mode --disable-slash-commands --no-session-persistence --model claude-sonnet-5-5 --system-prompt <rules>`,
the lead on stdin as one JSON object, cwd a fresh `mktemp -d`. The child environment drops every name starting with
ANTHROPIC_, AWS_, CLAUDE_CODE_USE_, GOOGLE_, VERTEX_ or CLOUD_ML_ and keeps CLAUDE_CODE_OAUTH_TOKEN (without it the
CLI falls back to its own stored login, which may have expired). `serve` refuses to start the claude-cli provider
when ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, ANTHROPIC_BASE_URL, CLAUDE_CODE_USE_BEDROCK or CLAUDE_CODE_USE_VERTEX
is set. n8n itself is started without CLAUDE_CODE_OAUTH_TOKEN in its environment (it can read `$env` in this setup).

Timeouts: each CLI start may take 120 s at most (`serve --cli-timeout`), and all starts of one lead share one
deadline of 270 s from the claim (`lead_agent/qualify.py`): a start is given the CLI timeout or what is left, a
start with less than a minute left is not made, and after the deadline the lead is answered 500 ("needs review"),
so the service has answered before the 300 s timeout of the "Qualify lead" node. The poster waits 330 s. A post that
still times out or cannot connect is stored with status 0.

When the run must stop: an error envelope (for example an expired login), a CLI that cannot start, a non-zero exit
with nothing on stdout, or the cap stop the batch. The service writes `start-N/service-stopped.json` with the reason,
answers that lead 503 and every later lead 503 at once, with no counted start; the workflow answers the webhook 503
without a row, the poster stops after the first 503 and prints why, and run_live.sh exits 1 and keeps every finished
row. Fix the cause, then RESUME. A timeout or unreadable output gets one counted retry first (`retry:qualify` or
`retry:repair`); a lead that still has no valid answer is answered 500 and gets a "needs review" row, and the
next lead is posted.

## What is stored (in `$R`, everything scrubbed at write time)
- `calls.jsonl`: one line per counted CLI start (`n`, `kind` qualify / repair / retry:qualify / retry:repair,
  `model`, `item` = lead ref, `ts`).
- `leads.sqlite3`: the service's `lead_hash` store, kept across starts (a released lead keeps its stored answer).
- `start-N/service-stopped.json`: only when the service stopped the run: the reason class, the lead and a short
  masked detail.
- `start-N/service.jsonl`: one row per service call: `lead_hash`, ref, outcome (qualified / error / stopped /
  duplicate / reused, or released / draft_failed from the workflow's failure paths),
  the reply (score, segment, reason, source, capped, repair calls), the parse problems, the number of calls, the
  summed `cost_usd`, the requested and the reported model, the service time and every CLI result envelope.
- `start-N/responses.jsonl`: what the webhook answered for each post, with `elapsed_ms` measured by the poster.
- `start-N/sheet/*.csv`, `start-N/drafts/*.eml`, `start-N/executions.json`, `start-N/workflow.json`,
  `start-N/check.json`: as in the offline run.
- Every e-mail address in a stored value or key of the service and poster rows is replaced by `<email>`; the
  envelope's `session_id` and `uuid` are replaced by fixed placeholders; an address inside the model's reason is
  masked before it reaches the sheet or the draft. A test (tests/contract/test_claude_cli.py) feeds a leaky reply
  through the service and checks that no raw value reaches disk.

## How the numbers are computed (`python -m lead_agent report`, from the stored rows only)
The last service row of each lead counts; leads whose last row is an error are listed as `leads_with_error` and
stay out of both agreement denominators ("the CLI did not answer" and "the model was wrong" are two numbers).
- agreement with the gold segment: answered leads whose stored segment equals the gold segment / answered leads.
- agreement with gold `qualified`: answered leads where (stored score at or above the threshold read from the
  workflow export) equals the gold label / answered leads.
- end-to-end time per lead: `elapsed_ms` (webhook in to response out, measured by the poster on the same host) of
  the post that produced the lead's final service row (its first post in the start that wrote that row), once per
  lead: mean, median and maximum over those posts answered 200. Every post answered otherwise (503, 502, 500,
  status 0) is listed on its own line under `failed_posts` with its start and time and is not in the mean.
- cost per lead: the summed `cost_usd` of all service rows / answered leads. This is the API-equivalent figure the
  CLI reports (`total_cost_usd`), not money paid; the CLI adds its own system prompt, so a bare API call would cost
  less.
- counted calls and repair calls: lines of `calls.jsonl` and its `repair` plus `retry:repair` lines.
