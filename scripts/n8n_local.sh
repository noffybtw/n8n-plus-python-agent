#!/usr/bin/env bash
# n8n_local.sh - one real n8n run on 127.0.0.1 with the lead service and the two local fakes.
# README "Run it" and the CI job n8n-smoke both call this script.
#
#   bash scripts/n8n_local.sh [OUT_DIR]
#
# Starts the service (python -m lead_agent serve), the Sheets fake and the SMTP sink, imports the SMTP
# credential (fake values, written here at run time) and the committed workflow export with the n8n CLI,
# publishes the workflow, starts n8n, posts the leads to the real webhook, stops n8n, exports the
# workflow again (sanitized) and reads the execution records from n8n's SQLite file (sanitized), then
# checks the outcome (scripts/check_run.py). Every port is free-picked at run time; n8n's user folder is
# a fresh mktemp dir; nothing outside OUT_DIR and that dir is written. Temp dirs stay in place.
#
# Env: N8N_CMD (default "n8n"; CI: "npx --yes n8n@2.49.9"), PYTHON (default python3),
#      LEADS (default data/leads.jsonl), REPEAT (refs posted a second time, default "L01"),
#      WORKFLOW (default workflows/lead-qualification.json), EXPECT (fake | any; default fake),
#      PROVIDER (fake | claude-cli; claude-cli also needs CALLS, CAP, MAX_REPAIRS: docs/LIVE.md).
# n8n 2.x blocks $env in expressions unless N8N_BLOCK_ENV_ACCESS_IN_NODE=false; the workflow reads its
# service URLs from $env, so this script sets that switch (for this local n8n only).
set -uo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
PY=${PYTHON:-python3}
N8N_CMD=${N8N_CMD:-n8n}
LEADS=${LEADS:-$repo/data/leads.jsonl}
REPEAT=${REPEAT:-L01}
WORKFLOW=${WORKFLOW:-$repo/workflows/lead-qualification.json}
EXPECT=${EXPECT:-fake}
PROVIDER=${PROVIDER:-fake}
out=${1:-$(mktemp -d "${TMPDIR:-/tmp}/n8n-local-out-XXXXXX")}
mkdir -p "$out" || exit 2
out=$(cd "$out" && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/n8n-local-XXXXXX") || exit 2
export PYTHONPATH="$repo${PYTHONPATH:+:$PYTHONPATH}" PYTHONDONTWRITEBYTECODE=1
echo "n8n_local: out $out"
echo "n8n_local: import path $("$PY" -c 'import lead_agent; print(lead_agent.__file__)')"

pids=()
stop_all() {
  for p in "${pids[@]}"; do kill "$p" 2>/dev/null; done
  for p in "${pids[@]}"; do wait "$p" 2>/dev/null; done
}
trap stop_all EXIT
wait_tcp() {  # wait_tcp <port> <seconds>
  for _ in $(seq 1 "$2"); do (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null && return 0; sleep 1; done
  return 1
}

read -r SVC_PORT SHEETS_PORT SMTP_PORT N8N_PORT BROKER_PORT < <("$PY" "$repo/scripts/free_ports.py" 5)

svc_args=(--port "$SVC_PORT" --provider "$PROVIDER" --db "$work/leads.sqlite3" --records "$out/service.jsonl")
if [ "$PROVIDER" = claude-cli ]; then
  svc_args+=(--calls "${CALLS:?CALLS is required with claude-cli}" --cap "${CAP:?}" --max-repairs "${MAX_REPAIRS:?}")
fi
(cd "$repo" && exec "$PY" -m lead_agent serve "${svc_args[@]}") >"$out/service.log" 2>&1 &
pids+=($!)
(cd "$repo" && exec "$PY" -m fakes.sheets_api --port "$SHEETS_PORT" --out "$out/sheet") >"$out/sheets.log" 2>&1 &
pids+=($!)
(cd "$repo" && exec "$PY" -m fakes.smtp_sink --port "$SMTP_PORT" --out "$out/drafts") >"$out/smtp.log" 2>&1 &
pids+=($!)
for p in "$SVC_PORT" "$SHEETS_PORT" "$SMTP_PORT"; do
  wait_tcp "$p" 30 || { echo "n8n_local: port $p did not open"; tail -5 "$out"/*.log; exit 3; }
done
echo "n8n_local: service, Sheets fake and SMTP sink are up"

export N8N_USER_FOLDER="$work/n8n-user" N8N_LISTEN_ADDRESS=127.0.0.1 N8N_PORT N8N_PROTOCOL=http
export N8N_RUNNERS_BROKER_PORT="$BROKER_PORT" N8N_RUNNERS_BROKER_LISTEN_ADDRESS=127.0.0.1
export N8N_DIAGNOSTICS_ENABLED=false N8N_VERSION_NOTIFICATIONS_ENABLED=false N8N_TEMPLATES_ENABLED=false
export N8N_PERSONALIZATION_ENABLED=false N8N_DYNAMIC_BANNERS_ENABLED=false N8N_HIRING_BANNER_ENABLED=false
export N8N_PUBLIC_API_DISABLED=true N8N_BLOCK_ENV_ACCESS_IN_NODE=false
export N8N_WORKFLOW_PUBLICATION_OUTBOX_POLL_INTERVAL_MS=1000  # default 15 s: the webhook comes up sooner
export LEAD_SERVICE_URL="http://127.0.0.1:$SVC_PORT" SHEETS_API_URL="http://127.0.0.1:$SHEETS_PORT" SHEET_ID=demo-leads
mkdir -p "$N8N_USER_FOLDER"

# the SMTP credential: obviously fake values, no user and no password (the sink has no AUTH)
cat >"$work/credentials.json" <<EOF
[{"id": "smtpSinkFake0001", "name": "SMTP sink (local fake)", "type": "smtp",
  "data": {"host": "127.0.0.1", "port": $SMTP_PORT, "secure": false, "disableStartTls": true}}]
EOF
cp "$WORKFLOW" "$work/workflow.json"
wf_id=$("$PY" -c 'import json,sys; d=json.load(open(sys.argv[1])); d=d[0] if isinstance(d,list) else d; print(d["id"])' "$work/workflow.json")
# n8n can read its environment in expressions here, so it never gets the CLI subscription token
cli() {
  echo "+ n8n $*" >>"$out/n8n-cli.log"
  env -u CLAUDE_CODE_OAUTH_TOKEN $N8N_CMD "$@" >>"$out/n8n-cli.log" 2>&1
}
cli import:credentials --input="$work/credentials.json" || { echo "n8n_local: import:credentials failed"; tail -20 "$out/n8n-cli.log"; exit 4; }
cli import:workflow --input="$work/workflow.json" || { echo "n8n_local: import:workflow failed"; tail -20 "$out/n8n-cli.log"; exit 4; }
cli publish:workflow --id="$wf_id" || { echo "n8n_local: publish:workflow failed"; tail -20 "$out/n8n-cli.log"; exit 4; }
echo "n8n_local: credential and workflow $wf_id imported, workflow published"

env -u CLAUDE_CODE_OAUTH_TOKEN $N8N_CMD start >"$out/n8n.log" 2>&1 &
n8n_pid=$!
pids+=($n8n_pid)
# ready = /healthz/readiness 200 AND the start log line that n8n prints after it activated the
# published workflows (readiness alone turns 200 before the webhooks are registered)
code=000
for i in $(seq 1 180); do
  code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$N8N_PORT/healthz/readiness" || true)
  [ "$code" = 200 ] && grep -q "Editor is now accessible" "$out/n8n.log" && break
  kill -0 "$n8n_pid" 2>/dev/null || break
  sleep 1
done
grep -q "Editor is now accessible" "$out/n8n.log" && [ "$code" = 200 ] || {
  echo "n8n_local: n8n not ready (readiness $code after $i s)"; tail -30 "$out/n8n.log"; exit 5; }
echo "n8n_local: n8n ready after about $i s"
# n8n 2.x registers published webhooks from its publication outbox, after start: wait until a GET on
# the POST-only webhook answers "not registered for GET requests" (that GET starts no execution)
hook="http://127.0.0.1:$N8N_PORT/webhook/lead-intake"
for j in $(seq 1 120); do
  curl -s "$hook" | grep -q "not registered for GET" && break
  sleep 1
done
curl -s "$hook" | grep -q "not registered for GET" || { echo "n8n_local: webhook not registered after $j s"; exit 5; }
echo "n8n_local: webhook registered after about $j more s"

repeat_args=()
for r in $REPEAT; do repeat_args+=(--repeat "$r"); done
"$PY" -m lead_agent post --url "http://127.0.0.1:$N8N_PORT/webhook/lead-intake" --leads "$LEADS" \
  --out "$out/responses.jsonl" "${repeat_args[@]}" || { echo "n8n_local: posting failed"; exit 6; }

kill "$n8n_pid"; wait "$n8n_pid"; echo "n8n_local: n8n stopped (exit code $? after SIGTERM, printed, not checked)"
cli export:workflow --id="$wf_id" --output="$work/export.json" || { echo "n8n_local: export failed"; exit 7; }
"$PY" "$repo/scripts/sanitize_export.py" "$work/export.json" "$out/workflow.json" || exit 7
"$PY" "$repo/scripts/read_executions.py" "$N8N_USER_FOLDER/.n8n/database.sqlite" "$out/executions.json" || exit 8
same=()
[ "$WORKFLOW" = "$repo/workflows/lead-qualification.json" ] && same=(--same-export "$WORKFLOW")
# shellcheck disable=SC2086  # REPEAT is a list of refs
"$PY" "$repo/scripts/check_run.py" "$out" --leads "$LEADS" --expect "$EXPECT" --repeat $REPEAT "${same[@]}"
rc=$?
echo "n8n_local: done, check exit $rc, outputs in $out"
exit $rc
