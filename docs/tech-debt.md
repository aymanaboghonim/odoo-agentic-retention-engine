# Technical debt register

Known shortcuts and drift. Each item has a reason, a plan, and an issue. Add an item when a shortcut is taken or found, and remove it in the PR that fixes it. Priority: **P1**, fix before real customer data; **P2**, fix with the next related change; **P3**, cleanup.

| ID | Debt | Why it matters | Plan | Priority | Issue |
| :-- | :-- | :-- | :-- | :-- | :-- |
| TD-1 | The embedding model is hardcoded in `src/engine/retrieval.py` (`MODEL_NAME`, `MODEL_REPOSITORY`). | A model change is a code change, and nothing stops an index built by one model from being queried by another. | Make it a validated setting, pin the model card in the facts register, and refuse an index built by a different model ([ADR-0038](adr/0038-retrieval-scope-policy-grounding-now-replies-next.md)). | P2 | #214 |
| TD-2 | 20 scripts and tests are named after project phases (`s2_*`, `s4_*`, `poc2_*`, `poc3_*`, `spike_*`), not by purpose. | Hard to find the right tool; the names describe history, not function. | Move one-off spike probes to `scripts/spikes/` and rename kept tools by purpose. It changes the evaluation fingerprint, so do it with the next planned prompt or dataset change. | P3 | #215 |
| TD-3 | A customer request that names a 7+ digit order number fails the phone-number check. | Safe (fails closed), but wrong for a real shop once order numbers reach 7 digits. | Exempt reference-shaped tokens from the phone pattern without weakening contact detection. | P1 | #218 |
| TD-4 | Some docs lag behind decisions: historical planning docs still read as current, and some spec checks say "not implemented yet". | A reader can't tell what is true today. | Full docs sync audit; #213 fixed the clearest drift. | P2 | #216 |
| TD-5 | Langfuse and its CloudFront relay are still running beside Grafana Agent Observability. | Two vendors, two key sets, and a relay for one purpose ([ADR-0036](adr/0036-agent-observability-replaces-langfuse.md)). | Evaluation runs move to Grafana, then Langfuse is removed. | P2 | #194, #195 |
| TD-6 | Held-out set v1 was read during a fix (#199), so it is no longer blind. | Its results now read better than the truth. | Held-out discipline ADR, then a new held-out v2 written without access to the prompt history. | P2 | #205, #206 |

## Accepted, not debt

- **The model name and the prompt are constants**, not settings (`proposal_provider.MODEL`, `VERSION`). Changing them must change the evaluation fingerprint and need a new live evaluation before a deploy (ADR-0031).
- **The cost estimate ignores cached-token discounts.** It is an upper bound by design, and billing drift alerts only when the bill is higher ([ADR-0037](adr/0037-openai-data-sharing-off-and-one-sided-billing-drift.md)).
