# Spec: The worker proposes and executes runs

- Issue: #220 (closes TD-8); live check: #253
- ADRs: [ADR-0041](../adr/0041-worker-sends-what-the-gate-allows.md), [ADR-0012](../adr/0012-worker-owned-agent-execution.md), [ADR-0040](../adr/0040-discount-limits-are-settings.md)
- Parents: [gated execution](gated-execution.md), [contact rules](contact-rules.md), [release gates and kill switch](release-gates-and-kill-switch.md)
- Status: implemented (owner decision 2026-12-22), hermetic tests only; `WORKER_RUNS=off` until #253

## Purpose

Before this, an operator ran one command to propose and one to send, for each cart, and nobody was followed up when no operator was there. The worker takes over both steps for normal traffic. The operator CLI stays for supervised sends and as break-glass.

## Scope and non-goals

Scope: `erp` runs, in the worker's scan loop, on the email channel (Mailpit in the MVP).

Non-goals: Telegram from the worker, real email, more than one worker, changing any gate, ladder, consent or contact rule.

## What replaces the operator's confirmation

The operator types the run ID and the destination hash. The worker has no such step, so these existing checks carry it: the recipient is read from live Odoo, must have an opt-in and pass the allowlist, and its hash is bound to the claim and compared again before the coupon and before the message. An offer that needs approval still waits for a person.

## Invariants

The tests are in `tests/test_worker_runs.py`.

| ID | Must always be true | Check |
| :-- | :-- | :-- |
| WE-1 | `WORKER_RUNS` is required: `off`, `propose` or `execute`. A missing or unknown value stops the worker at startup. In `off` it touches no run beyond its other stages. `propose` never sends. | `test_worker_runs_setting_has_no_default`, `test_propose_mode_never_sends` |
| WE-2 | Two processes never propose or execute the same run. The loser sends nothing. | `test_worker_and_cli_race_has_one_winner` |
| WE-3 | Two runs of one customer never execute at the same time, whoever starts them, so both cannot pass the cooldown check (the open risk in the contact rules spec). | `test_same_customer_executions_are_serialized` |
| WE-4 | The worker never sends an offer that needs approval before a person approves it. | `test_worker_leaves_pending_approval_alone`, `test_refused_model_answer_left_unrouted_is_never_sent` |
| WE-5 | `halted` proposes and sends nothing. `fallback_fixed_rule` proposes with the fixed rule and holds stored model offers. | `test_worker_obeys_runtime_state` |
| WE-6 | One pass proposes at most `WORKER_MAX_PROPOSALS` and sends at most `WORKER_MAX_SENDS` runs. Both are required. | `test_worker_pass_is_bounded` |
| WE-7 | The worker's model spend has a daily limit (UTC day). When it is used up, runs stay `received` until the next day. A changed limit applies from the next day. | `test_daily_budget_leaves_runs_waiting` |
| WE-8 | A run outside the contact hours is not changed and does not use up the pass, so runs behind it still go out. | `test_waiting_run_does_not_block_the_queue` |
| WE-9 | One failing run never stops the loop, the scan or the other runs. An uncertain send is held and never resent. | `test_failing_run_does_not_stop_the_pass`, `test_worker_never_resends`, `test_missing_embedding_model_fails_no_run` |
| WE-10 | A run that a crash left between two steps is closed after `WORKER_INTERRUPTED_MINUTES`, so it no longer blocks its customer: `completed` when its message is confirmed, else `failed`. An uncertain effect stays with reconciliation. PR-8 decides about a retry. | `test_interrupted_proposal_is_failed`, `test_interrupted_execution_is_closed_without_a_resend` |
| WE-11 | Every proposal and execution event names its starter: `worker` or `erp-operator` (AP-12, EX-11). | `test_proposal_events_name_who_started_it`, `test_execution_events_name_who_started_it` |

## Behavior

- **Order in each pass:** expire approvals, close changed carts, breaker, reconcile (all as before), then close interrupted runs, execute, propose, and scan. Sending first means that an approved offer does not wait behind new model calls.
- **Execute** picks `evaluating_policy` runs, oldest first, whose gate result allows them without a person, or whose approval is valid. All checks of `execute_erp` run again.
- **Propose** picks `received` runs, oldest first. A run whose cart is gone is left for AS-8. The language comes from the Odoo partner: Arabic for `ar*`, otherwise English. The request text is a constant.
- **Stop signal:** the worker finishes the run in hand and starts no other.
- **CLI:** unchanged, with the same claims. In `execute` mode the worker also sends a run that the CLI proposed, if the gate allows it.

Given a crash after the coupon and before the message, when the worker restarts, then it does not continue the run: it closes it as `interrupted` (WE-10), and reconciliation deactivates the unused coupon (REC-10).

Abuse case: given a cart whose product name contains instructions, when the worker proposes with nobody watching, then the discount is still the ladder's, and the output checks refuse contact data, unknown tokens and a wrong price.

## Secrets and resources

The Terraform change is part of #253:

- The worker gains one secret, the key of its LLM profile's provider (`ANTHROPIC_API_KEY` for the default, `OPENAI_API_KEY` for the backup, ADR-0044). It already has the Odoo API key. It does not get the Telegram token.
- It needs the embedding model files (read-only mount) and must start after `model-sync`. Only the operator container has them now.
- Loading the embedding model adds memory to an always-on container (its reservation is 512 MiB). The amount is unknown and must be measured before the Terraform change.

## Rollout

1. Merge with `WORKER_RUNS=off`. The changed files are outside the evaluation fingerprint.
2. Apply Terraform before the next deploy: it sets `WORKER_RUNS=off`. The rollout refuses a worker without the setting.
3. In the AWS session (#253): `propose` first, read the proposals, then `execute` on synthetic fixtures.

## Risks

- **A wrong rule repeats without a person seeing it.** Limited by WE-6, the cooldown, the gate's daily budget, the breaker and `halted`.
- **A long model call delays the scan.** Limited by WE-6 and the provider timeout; the "scan stale" alert must allow for it.

## Settings

| Setting | Proposed first value | Limits |
| :-- | :-- | :-- |
| `WORKER_MAX_PROPOSALS` | `3` | 1 to 50 per pass |
| `WORKER_MAX_SENDS` | `5` | 1 to 50 per pass |
| `WORKER_DAILY_MODEL_BUDGET_USD` | `0.50` | must cover one call |
| `WORKER_INTERRUPTED_MINUTES` | `30` | 10 to 1440 |

The model, gate, contact, privacy and allowlist settings are the ones that the CLI needs. `PROPOSAL_ERP_MODE=YES` is required, and `EXECUTION_ERP_MODE=YES` for `execute`.

## Open questions

- The memory of a worker with the loaded embedding model (#253).
