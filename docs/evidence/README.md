# Evidence

`executions.json`: n8n's own execution records of the results run (results/20261218-n8n), read from n8n's SQLite
file by `scripts/read_executions.py` after n8n stopped. One record per webhook post, in order: status, mode, the
nodes that ran with the item count of each output (output 1 of "Qualify lead" is its error output), and the
service reply as n8n received it. Timestamps, execution ids, headers and the leads themselves are left out; e-mail
addresses are masked. It is the same file as results/20261218-n8n/executions.json.

No canvas screenshot: the workflow diagram in README.md is generated from the export.
