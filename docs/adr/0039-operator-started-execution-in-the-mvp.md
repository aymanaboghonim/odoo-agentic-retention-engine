# ADR-0039: Operator-started execution in the MVP; worker-owned execution stays the target

- Status: accepted (owner, 2026-11-30)
- Date: 2026-11-30
- Issue: #213
- Supersedes in part: [ADR-0012](0012-worker-owned-agent-execution.md), for the MVP only: which process runs `propose` and `execute`. Its target and its other rules stay.

## Context

ADR-0012 says the worker runs every workflow and is the only entrypoint that writes to Odoo or sends messages. The design review (#213) compared that with the code:

- **Worker** (`full_stack_worker`): scans carts, creates runs, expires approvals, trips the breaker, and reconciles held runs. Its one Odoo write is deactivating a proven orphan coupon (ADR-0030).
- **Operator CLI** (`erp_cli`, in the `operator` container, [ADR-0027](0027-operator-container-in-core-task.md)): the only entrypoint that proposes and executes an ERP run. It calls the model, creates the coupon and sends the message. `full_stack_proposal` proposes for the synthetic capacity fixture only.
- **Approval API:** records decisions. It never reaches Odoo, channels or the model (BND-1).

The operator steps were a choice for a supervised MVP: `execute` needs an exact human confirmation of the run ID and the destination hash ([deployment spec](../specs/aws-mvp-deployment.md)). No ADR recorded it, and several documents still say "only the worker".

## Decision

1. **In the MVP an operator starts each proposal and each execution.** The safety does not come from which process runs it: the ladder, the gate recheck, the approval binding, the execution claim and the recorded effects are in the shared code.
2. **Worker-owned execution stays the target for normal traffic** (TD-8, #220). Reminders depend on timing, and one command per cart does not scale.
3. **After that, the CLI stays as an audited exception:** supervised first sends, investigating one run, and break-glass when the worker can't run.
4. **The CLI is not a way around the rules.** It has no discount option. The gate rejects a non-zero discount that is not the ladder's, and a discount above 15% even with human approval. A `halted` engine refuses. It needs a run that the worker already created. A special discount, if the business wants one, is a ladder or policy change with its own ADR.

## Alternatives

- **Make operator execution permanent.** Rejected: it drops unattended follow-up, which is the point of the product.
- **Remove the CLI when the worker executes.** Rejected: supervised and break-glass use has real value.
- **Build worker execution first.** Rejected for now: it changes runtime behavior and needs its own spec, secrets review and live checks.

## Consequences

- The MVP is supervised, not autonomous, and the documents say so.
- The operator container holds the OpenAI and Telegram secrets; the always-on worker does not.
- **Audit gap:** execution events record `actor="worker"` even when an operator started them, and model proposals record `system` (TD-9, #221).
