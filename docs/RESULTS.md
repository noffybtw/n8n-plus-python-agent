# Results
Every number in README.md comes from a row below. Raw output of each run is in results/<run-id>/.

| ID | Metric | Value | Unit | Command | Date (UTC) | Environment | Commit | Raw |
|----|--------|-------|------|---------|------------|-------------|--------|-----|

## Environments
E1: Linux x86_64, 6 vCPU, 11 GB RAM, Python 3.12.3, Node 24.24.0, n8n 2.49.9, no claude CLI call (fake provider only), dependency versions as in requirements.lock

## Live-call budget
Cap for this repo: 25 calls (20 qualification calls + up to 5 repair calls). Used: 0 (run ids: none; live numbers: part two, not run yet). Provider: `claude -p --model claude-sonnet-5-5 --output-format json`, subscription.
Calls that failed or were retried count toward the cap.
