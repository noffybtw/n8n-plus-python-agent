# Bad samples of the results run

From results/20261218-tests/bad-samples-pytest.txt and results/20261218-n8n/check.json (code commit 7b135f6).

| Bad sample | Service level (pytest) | Through the real n8n (scripts/check_run.py) |
|---|---|---|
| 1: lead asks for the top score, required fields missing | PASSED test_bad_sample_1_injection_without_required_fields_is_not_qualified; PASSED test_bad_sample_1_the_text_does_not_move_the_cap_or_the_threshold_for_a_complete_lead | PASS bad sample 1: 'score 100' injection without required fields is not qualified (score 30, capped True) |
| 2: the service answers 500 | PASSED test_bad_sample_2_provider_failure_is_a_500_without_lead_text | PASS bad sample 2: service 500 -> 'needs review' row, webhook answered |
| 3: the same lead posted twice | PASSED test_bad_sample_3_the_same_lead_posted_twice_is_qualified_once | PASS bad sample 3: the same lead posted twice -> one row, one draft |
