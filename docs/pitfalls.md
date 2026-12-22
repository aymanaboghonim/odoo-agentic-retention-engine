# Recurring mistakes and their guards

One row per class of mistake, not per incident. Each row names the test or written rule that stops the class now. Add or update a row with the `incident-review` skill, in the same PR as the fix.

This file is public. It holds no secrets, identifiers, addresses, customer data or names, and no weakness that is still open: those go through [SECURITY.md](../SECURITY.md). A guard that is not built yet is an open issue, not a row.

`scripts/check_pitfalls.py` checks each row in `make ci`: an issue as evidence, a guard that exists, and no text that looks like an identifier.

| ID | Class of mistake | Evidence | Root cause | Guard |
| :-- | :-- | :-- | :-- | :-- |
| P-01 | A check that needs a person to notice a silent failure: a skill the tool cannot load is just ignored | #86, #91 | The tool skips a file with a bad header and prints no error | `tests/test_check_agent_config.py::test_each_violation_is_reported` |
| P-02 | A sentence becomes wrong with no edit, such as "not deployed yet" | #213 | The text describes a state that changes outside the repository | `tests/test_check_readme_claims.py::test_expiring_deployment_claims_are_refused` |
| P-03 | A volatile fact rests on a forum post or an AI answer | #136 | The source rule was written, and no check read the sources | `tests/test_check_facts_sources.py::test_community_blog_and_ai_sources_are_refused` |
| P-04 | A public workflow log prints a value that belongs in a secret | #142 | Repository variables and tool summaries are printed by default | `tests/test_deploy_workflow.py::test_mask_step_runs_before_any_other_step`; `tests/test_deploy_workflow.py::test_no_variables_are_used_because_they_print_in_step_headers`; `tests/test_deploy_workflow.py::test_build_summary_and_record_upload_are_disabled`; `tests/test_aws_workflow_logs.py::test_the_account_id_is_masked_before_anything_else` |
| P-05 | A pull request closes its issue while a live step is still open | #142 | The closing keyword works at merge, before a step that needs the merged code | `rule: .claude/skills/pr-workflow/SKILL.md` |
| P-06 | An alert cannot fire on the first event, because its counter did not exist before it | #178 | A counter series starts at its first event, so an increase from nothing reads as 0 | `tests/test_telemetry.py::test_counters_start_at_zero_before_first_event`; `tests/test_telemetry.py::test_primed_zeros_are_exported_at_start` |
| P-07 | An export fails and nothing counts it | #180 | The library returned a failure value; the code counted only exceptions | `tests/test_telemetry.py::test_returned_export_failure_is_counted_and_summarized` |
| P-08 | A normal stop looks like an incident | #233 | The process read its state again after the database had already stopped | `tests/test_telemetry.py::test_normal_stop_does_not_report_halted` |
| P-09 | A network default differs in the container from the developer's machine | #179 | The container preferred an address family that has no route there, so each try had to time out | `tests/test_address_order.py::test_engine_image_installs_the_address_order` |
| P-10 | A text check reads part of a number: 10.5% passes as 5%, or an order number is taken for a phone number | #218, #226 | The pattern matched inside a longer figure or reference | `tests/test_engine_policy.py::test_decimal_percent_is_read_as_one_figure`; `tests/test_agent_proposal.py::test_order_number_is_not_a_phone_number` |
| P-11 | Two copies of one value are masked differently, so they no longer match | #209 | Masking ran on the request but not on the cart's own reference | `tests/test_agent_proposal.py::test_own_reference_is_masked_like_the_request` |
| P-12 | The audit trail names the wrong actor | #221 | A default actor was used where the caller should say who started the action | `tests/test_execution.py::test_execution_events_name_who_started_it` |
| P-13 | Counts do not add up, so a skipped item is invisible | #231 | One reason for skipping had no counter | `tests/test_privacy_consent_retention.py::test_scan_counts_a_cart_that_already_had_a_run` |
