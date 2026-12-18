# ADR-0040: The maximum discount and the auto-approve limit are settings

- Status: accepted (owner, 2026-12-18)
- Date: 2026-12-18
- Issue: #241
- Supersedes in part: [ADR-0018](0018-financial-safety-gate-decisions.md) and [ADR-0035](0035-deterministic-discount-ladder.md), only where they fix 15% and 10% in code. Their other rules stay.

## Context

The gate read `GATE_AUTO_MAX_PERCENT` and `GATE_HARD_CAP_PERCENT`, but the code also had a fixed ceiling of 15%. A shop that wanted a 20% offer had to change code. The owner's rule is configuration over code: a business decision is a setting.

What protects the shop's money does not depend on that ceiling. The gate still checks the margin floor per category, the daily budget, the one coupon per cart a day, the ladder, and human approval above the auto-approve limit. Approval cannot waive any of them.

## Decision

1. **`GATE_HARD_CAP_PERCENT` and `GATE_AUTO_MAX_PERCENT` decide the limits.** The defaults stay 15 and 10. The code only checks `0 <= auto <= cap < 100`.
2. **Every deployment sets both values on purpose.** Compose, `.env.example` and the AWS runbook list them.
3. **A discount above the configured cap is rejected, even with human approval** (SG-1). Above the auto-approve limit it needs a human (SG-3).
4. **The release evaluation keeps its own fixed configuration** (10% and 15%), so its results stay comparable between runs.

## Alternatives

- **Keep the 15% ceiling in code.** Rejected: it is a business decision, and the margin floor is the real limit.
- **Required settings with no default.** Rejected for now: every test and script config would change, for no safety gain, because the margin floor and the budget are already required.

## Consequences

- Raising the cap is a settings change and a restart. It needs no code review, so the person who changes it owns the decision.
- A wrong high cap is still limited by the margin floor and the daily budget.
