# ADR-0041: The worker proposes, and sends what the gate allows without a person

- Status: accepted (owner, 2026-12-22)
- Date: 2026-12-22
- Issue: #220
- Supersedes in part: [ADR-0039](0039-operator-started-execution-in-the-mvp.md), decision 1 only (an operator starts each proposal and execution). Its other rules stay, and [ADR-0012](0012-worker-owned-agent-execution.md) applies again.

## Context

An operator had to run one command to propose and one to send, for each cart. Without an operator nobody was followed up. The contact hours, the cooldown at send time (#227) and the retry rule (#232) are now enforced in code, which was the condition for unattended sends.

The open question was which offers may go out without a person.

## Decision

1. **The worker proposes and executes ERP runs** through the same services as the CLI. It has no rule of its own ([spec](../specs/worker-execution.md)).
2. **It sends what the gate already allows without a person:** a reminder without a discount, or a discount up to `GATE_AUTO_MAX_PERCENT`. Anything above waits for an approver.
3. **`WORKER_RUNS` has no default:** `off`, `propose` or `execute`. Every deployment chooses.
4. **Each pass is bounded,** and the model has a daily budget. The numbers are required settings.
5. **One execution per customer at a time,** for the worker and the CLI, with a PostgreSQL advisory lock. Otherwise two runs could both pass the cooldown check.
6. **The worker sends email only** and does not get the Telegram token.

## Alternatives

- **A person approves every message.** Rejected by the owner: the gate already defines what needs a person, and this keeps the manual step for every cart.
- **The worker only proposes.** Kept as a mode for a careful start, not as the target.
- **A row lock on the customer's runs instead of an advisory lock.** Rejected: it would keep a transaction open during calls to Odoo and the mail server.

## Consequences

- A wrong rule can now repeat without a person seeing it. The limits per pass, the cooldown, the daily budgets, the breaker and `halted` bound it.
- In `execute` mode the worker also sends a run that an operator proposed with the CLI, if the gate allows it. For a supervised first send, use `propose` or `off`.
- The always-on worker gets the OpenAI key and the embedding model, so it needs more memory. The amount is measured before the first live run.
