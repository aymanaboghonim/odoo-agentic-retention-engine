# Technical debt register

Known shortcuts and drift. Each item has a reason, a plan and an issue. Add an item when a shortcut is taken or found, and remove it in the PR that fixes it. Priorities P1 to P3 are defined in [process.md](process.md#priority).

| ID | Debt | Why it matters | Plan | Priority | Issue |
| :-- | :-- | :-- | :-- | :-- | :-- |
| TD-1 | The embedding model is a code constant, not a setting. The revision is pinned and an index built by another model is refused (`src/engine/retrieval.py`). | A model change needs a code change, a reindex and a new evaluation. | Decide on a validated setting with the next planned evaluation, or accept the constant ([ADR-0038](adr/0038-retrieval-scope-policy-grounding-now-replies-next.md)). | P3 | #214 |
| TD-2 | 41 files are named after project phases (`s2_*`, `s3_*`, `s4_*`, `poc2_*`, `poc3_*`, `spike_*`): 24 in `scripts/`, 17 in `tests/`. | Hard to find the right tool; the names describe history, not function. | Rename kept tools by purpose and move one-off probes to `scripts/spikes/`. Four of them are covered by the evaluation fingerprint, so do it with the next planned evaluation. | P3 | #215 |
| TD-3 | A customer request that names a 7+ digit order number fails the phone-number check. | Safe (fails closed), but wrong for a real shop once order numbers reach 7 digits. | Exempt reference-shaped tokens from the phone pattern without weakening contact detection. | P1 | #218 |
| TD-4 | Some docs lag behind decisions, and some spec checks say "not implemented yet". | A reader can't tell what is true today. | Full docs sync audit; #213 fixed the clearest drift. | P2 | #216 |
| TD-5 | Langfuse and its CloudFront relay still run beside Grafana Agent Observability. | Two vendors, two key sets, and a relay for one purpose ([ADR-0036](adr/0036-agent-observability-replaces-langfuse.md)). | Evaluation runs move to Grafana, then Langfuse is removed. | P2 | #194, #195 |
| TD-6 | Held-out set v1 was read during a fix (#199), so it is no longer blind. | Its results can read better than they would on an unseen set. | Held-out discipline ADR, then a new held-out v2. | P2 | #205, #206 |
| TD-7 | The README evaluation numbers are copied by hand. | They go stale: they cited the #87 report until #213. | The report PR rewrites the marked block, and CI compares it with the newest report. | P2 | #219 |
| TD-8 | Proposals and executions run only when an operator starts them; ADR-0012 gives them to the worker. | No unattended follow-up, and one command per cart does not scale. | Worker-owned propose and execute, starting with a spec ([ADR-0039](adr/0039-operator-started-execution-in-the-mvp.md)). | P1 | #220 |
| TD-9 | Execution events record `actor="worker"` and model proposals `system`, also when an operator started them. | The audit trail names the wrong actor. | Pass the real actor. Part of it is fingerprint-covered. | P2 | #221 |
| TD-10 | `full_stack_*` and `capacity_proposal` are named by history; `db.py` and `telemetry.py` are over 1,300 lines; `ports.GatedExecutor` is used only by tests. | Harder to navigate. No behavior problem. | Rename or split with #215 and the next planned evaluation. | P3 | #222 |
| TD-11 | The gate's message check splits on `.`, so `10.5%` is read as `5%` and a valid offer is rejected. | Fails closed. No effect today: the ladder has whole numbers only. | Read decimal percents as one figure. Fingerprint-covered, so do it with the next planned evaluation. | P2 | #226 |
| TD-12 | Two policy rules are enforced in no path (model, fixed or fallback): allowed local hours, and stating the coupon expiry in the message. The cooldown is checked when a run is created, not before the send. Fixed and fallback proposals record no `policy_sources`. | A message could go out at a wrong hour, or without the coupon terms that the policy requires. Consent and the discount rules are enforced in every path. | Enforce the hours and the cooldown before the send, and state the expiry. Starts with a spec; part of it is fingerprint-covered. | P1 | #227 |

## Accepted, not debt

- **The model name and the prompt are constants**, not settings (`proposal_provider.MODEL`, `VERSION`). Changing them must change the evaluation fingerprint and need a new live evaluation before a deploy ([ADR-0031](adr/0031-live-evaluation-workflow-and-fingerprint-deploy-gate.md)).
- **The cost estimate ignores cached-token discounts.** It is an upper bound by design, and billing drift alerts only when the bill is higher ([ADR-0037](adr/0037-openai-data-sharing-off-and-one-sided-billing-drift.md)).
