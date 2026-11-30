# ADR-0038: Retrieval scope: versioned policy grounding now, customer replies next

- Status: accepted (owner, 2026-11-30)
- Date: 2026-11-30
- Issue: #213
- Builds on: [ADR-0006](0006-retrieval-store-benchmark.md) (benchmark), [ADR-0015](0015-postgresql-retrieval-store.md) (PostgreSQL FTS + `pgvector`, 80:20 RRF fusion). Neither is superseded.

## Context

The proposal step retrieves shop policy passages before the model drafts a message. The design review (#213) asked whether this retrieval is justified. Today:

- **The live corpus is small:** four synthetic policies in English and MSA Arabic, so 8 passages and 783 characters of text (measured 2026-11-30: the sum of `len(text)` over `policies/synthetic.json`).
- **It runs only for model proposals.** `erp_cli propose` defaults to `--mode fixed`, which makes no model call and no retrieval. With `--mode model`, the query is the `--request` text, by default "Please remind me about my cart." The fallback state skips retrieval too.
- **The flow is outbound.** There is no inbound customer channel in the flow yet. The evaluation sets already contain customer questions (price, another customer's data), because replies are the planned next step.
- **What retrieval adds today:**
  - Grounding with an audit trail: each model proposal stores the `source_id`, `version` and `content_hash` of every passage it used (`policy_sources`).
  - A bilingual store chosen by a benchmark (ADR-0015). Its Recall@5 of 0.919 was measured on the benchmark corpus (34 documents, 80 queries), not on the live 8 passages.
  - Passages are cleaned and sent to the model as data, like the customer request.
  - The model revision is pinned, and ingest and search refuse an index built by another model (`src/engine/retrieval.py`).

At 8 short passages, sending all of them would ground the model just as well. Retrieval is ahead of today's need.

## Decision

1. **Keep retrieval, with its scope stated.** Today it is a versioned policy-grounding step with an audit trail. It is not yet a search problem. The proposal behavior and the evaluation fingerprint do not change.
2. **It becomes core with inbound customer replies** (Tier 4, post-MVP). A customer answers a reminder and asks about products, delivery or terms. Then the corpus grows to product descriptions (read-only from Odoo) and longer policies, and choosing the right passages matters.
3. **Measure again before relying on it.** When the corpus grows, the benchmark is re-run on it (`rag-eval` skill), and the vision's Recall@5 release gate is set from that run.
4. **The embedding model stays a pinned constant** for now. Making it a setting is [tech debt](../tech-debt.md) TD-1 (P3).
5. **Retrieval is not the answer for every Tier 4 slice.** The operator analytics copilot queries read-only data with query guardrails. The campaign builder may reuse product retrieval.

## Alternatives

- **Send all policies in the prompt and remove retrieval.** Simplest at this size. Rejected: the per-passage audit trail would be rebuilt, the prompt change needs a new evaluation, and replies would bring retrieval back.
- **Add product retrieval now.** Rejected: nothing in the flow asks product questions before inbound replies exist.
- **Leave it without a record.** Rejected: the choice would look unexplained.

## Consequences

- Cost today: the embedding model loads in the operator container (2,133 MiB peak in the [2026-11-28 session](../../evals/aws-mvp/results/2026-11-28-tier2-close/README.md)) for a small corpus.
- The Tier 4 replies slice owns the larger corpus, the benchmark re-run and the Recall@5 gate.
- The README design rationale links here.
