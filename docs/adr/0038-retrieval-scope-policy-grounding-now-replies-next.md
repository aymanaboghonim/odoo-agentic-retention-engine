# ADR-0038: Retrieval scope: versioned policy grounding now, customer replies next

- Status: accepted (owner, 2026-11-29)
- Date: 2026-11-29
- Issue: #213
- Builds on: [ADR-0006](0006-retrieval-store-benchmark.md) (benchmark), [ADR-0015](0015-postgresql-retrieval-store.md) (PostgreSQL FTS + `pgvector`, 80:20 RRF fusion). Neither is superseded.

## Context

The proposal step retrieves shop policy passages before the model drafts a message. The design review of 2026-11-29 (#213) asked whether this retrieval is justified. Today:

- **The live corpus is small:** four synthetic policies (consent, contact schedule, message tone, coupon terms), each in English and MSA Arabic, about 3,200 characters in all (`policies/synthetic.json`).
- **The proposal is outbound:** the engine contacts a customer about an abandoned cart. ERP runs send a fixed request ("Please remind me about my cart."), and there is no inbound customer channel yet. The evaluation sets still test customer questions (price, stock, another customer's data), because replies are the planned next step.
- **What retrieval adds today:**
  - **Grounding with an audit trail.** Every proposal stores the `source_id`, `version` and `content_hash` of each passage it used (`policy_sources`). An operator can prove which policy version shaped a message.
  - **A bilingual retrieval path that was measured.** The store was chosen by a benchmark, not by assumption (ADR-0015).
  - **Untrusted-data handling.** The passages are cleaned and treated as data, like the customer request.

At four policies, sending every passage would ground the model just as well. Retrieval is ahead of today's need.

## Decision

1. **Keep retrieval, with its scope stated honestly.** Today it is a versioned policy-grounding step with an audit trail, sized for growth. It is not yet a search problem. The proposal behavior and the evaluation fingerprint do not change.
2. **Retrieval becomes core with customer replies** (post-MVP roadmap, Tier 4): a customer answers a reminder and asks about products, delivery or terms. Then the corpus grows to the product catalog (descriptions from Odoo) and longer policy documents, and selecting the right passages matters.
3. **Re-measure before relying on it.** When the corpus grows, the retrieval benchmark (`rag-eval` skill) is re-run on the new corpus and the Recall@5 release gate from the vision is set from it.
4. **The embedding model becomes a setting** with its model card pinned in the facts register. It is hardcoded today ([tech debt](../tech-debt.md), TD-1).

## Alternatives

- **Send all policies in the prompt and remove retrieval.** Simplest today, and just as accurate at this size. Rejected: the audit trail would need rebuilding, and the replies step would bring retrieval back.
- **Leave it as it is, without a record.** Rejected: the choice would look unjustified to anyone reading the code.

## Consequences

- The README's design rationale explains retrieval in one line and links here.
- The Tier 4 replies slice owns the larger corpus, the benchmark re-run and the Recall@5 gate.
