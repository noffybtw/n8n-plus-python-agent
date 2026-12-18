# Results
Every number in README.md comes from a row below. Raw output of each run is in results/<run-id>/.

| ID | Metric | Value | Unit | Command | Date (UTC) | Environment | Commit | Raw |
|----|--------|-------|------|---------|------------|-------------|--------|-----|
| R1 | tests passed on a fresh clone of the code commit | 164 | tests | `pytest -p no:cacheprovider -W ignore::UserWarning` | 2026-12-18 | E1 | 7b135f6 | results/20261218-tests/pytest.txt |
| R2 | service-level bad-sample tests passed | 4/4 | tests | `pytest -p no:cacheprovider -W ignore::UserWarning -rA tests/unit/test_bad_samples.py` | 2026-12-18 | E1 | 7b135f6 | results/20261218-tests/bad-samples-pytest.txt |
| R3 | real n8n run, twenty leads and L01 again: checks passed | 13/13 | checks | `bash scripts/n8n_local.sh` (fake provider, real n8n 2.49.9) | 2026-12-18 | E1 | 7b135f6 | results/20261218-n8n/check.json |
| R4 | real n8n run: posts the webhook answered with 200 | 21/21 | posts | `bash scripts/n8n_local.sh` (fake provider, real n8n 2.49.9) | 2026-12-18 | E1 | 7b135f6 | results/20261218-n8n/check.json |
| R5 | real n8n run: rows the Sheets fake received | 20 | rows | `bash scripts/n8n_local.sh` (fake provider, real n8n 2.49.9) | 2026-12-18 | E1 | 7b135f6 | results/20261218-n8n/check.json |
| R6 | real n8n run: reply drafts the SMTP sink received | 11 | drafts | `bash scripts/n8n_local.sh` (fake provider, real n8n 2.49.9) | 2026-12-18 | E1 | 7b135f6 | results/20261218-n8n/check.json |
| R7 | real n8n run: 'needs review' rows (the lead the fake provider fails on) | 1 | rows | `bash scripts/n8n_local.sh` (fake provider, real n8n 2.49.9) | 2026-12-18 | E1 | 7b135f6 | results/20261218-n8n/check.json |
| R8 | real n8n run: median end-to-end time per lead, webhook in to response out (fake provider, no model call) | 400 | ms | `bash scripts/n8n_local.sh` (fake provider, real n8n 2.49.9) then `python -m lead_agent report` | 2026-12-18 | E1 | 7b135f6 | results/20261218-n8n/summary.json |
| R9 | CI smoke steps run locally (L01, L02, L03, the 500 lead L05, L01 again): checks passed | 10/10 | checks | `LEADS=data/smoke.jsonl bash scripts/n8n_local.sh` | 2026-12-18 | E1 | 7b135f6 | results/20261218-n8n-smoke/check.json |
| R10 | real n8n run with the SMTP sink down (smoke leads): checks passed, incl. no lead lost | 11/11 | checks | `FAULT=smtp-down LEADS=data/smoke.jsonl bash scripts/n8n_local.sh` | 2026-12-18 | E1 | 7b135f6 | results/20261218-n8n-smtp-down/check.json |
| R11 | real n8n run with the Sheets fake down until the poster stopped, then the leads again: checks passed, incl. no lead lost | 12/12 | checks | `FAULT=sheets-down LEADS=data/smoke.jsonl bash scripts/n8n_local.sh` | 2026-12-18 | E1 | 7b135f6 | results/20261218-n8n-sheets-down/check.json |

## Environments
E1: Linux x86_64, 6 vCPU, 11 GB RAM, Python 3.12.3, Node 24.24.0 and n8n 2.49.9 from a local install, every service on 127.0.0.1, no claude CLI call (fake provider only), dependency versions as in requirements.lock (pip freeze of the tested venv)

## Live-call budget
Cap for this repo: 25 calls (20 qualification calls + up to 5 repair calls). Used: 0 (run ids: none; live numbers: part two, not run yet). Provider: `claude -p --model claude-sonnet-5-5 --output-format json`, subscription.
Calls that failed or were retried count toward the cap.

R1 and R2 run with `-W ignore::UserWarning`: starlette warns at import that its TestClient on httpx is deprecated, and the warning summary would print the venv path into the raw file; the counts are the same without it. R1 to R11 come from one fresh `--no-local` clone of the code commit; their raw files are copied unchanged from that run.
