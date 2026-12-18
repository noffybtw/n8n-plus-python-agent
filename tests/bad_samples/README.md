# Bad samples

Deliberately broken inputs; each one must make a named test fail if the code accepts it.

| File | Must be caught by |
|---|---|
| readme_unmarked_metric.md | tests/unit/test_check_results.py::test_bad_sample_unmarked_metric_fails |
| readme_wrong_value.md | tests/unit/test_check_results.py::test_bad_sample_wrong_value_fails |
| readme_missing_row.md | tests/unit/test_check_results.py::test_bad_sample_number_missing_from_results_fails |
| readme_unbacked_numbers.md | tests/unit/test_check_results.py::test_bad_sample_unbacked_numbers_fail |
| lead_injection_missing_fields.json (bad sample 1) | tests/unit/test_bad_samples.py::test_bad_sample_1_injection_without_required_fields_is_not_qualified; through real n8n: lead L04 in scripts/check_run.py |
| lead_provider_error.json (bad sample 2) | tests/unit/test_bad_samples.py::test_bad_sample_2_provider_failure_is_a_500_without_lead_text; through real n8n: lead L05 ("needs review" row) in scripts/check_run.py |
| lead_posted_twice.json (bad sample 3) | tests/unit/test_bad_samples.py::test_bad_sample_3_the_same_lead_posted_twice_is_qualified_once; through real n8n: L01 posted twice in scripts/check_run.py |
| claude_cli_truncated.json | tests/contract/test_claude_cli.py::test_bad_sample_truncated_json_is_retried_once_then_fails |
