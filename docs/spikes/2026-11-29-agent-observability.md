# Spike #190: Grafana Agent Observability as a Langfuse replacement

Date: 2026-11-29. Facts: `F-106` (official docs), `F-107` (our measurement). Probe: [`scripts/spike_agent_o11y.py`](../../scripts/spike_agent_o11y.py). Decision proposal: [ADR-0036](../adr/0036-agent-observability-replaces-langfuse.md).

## Why

We export telemetry to two vendors:

- Grafana Cloud gets traces, metrics and logs.
- Langfuse Cloud gets generations.

Langfuse is IPv4-only, so the IPv6-only MVP host reaches it through a CloudFront relay (ADR-0029, `F-078`, `F-089`). The Grafana OTLP gateway has AAAA records. If Grafana covers our generation use, we drop one vendor, one key pair and the relay.

## What we ran

- **Probe:** one synthetic span through plain OpenTelemetry OTLP/HTTP to the stack's normal us-east-2 gateway. It carried the keys the engine's `aorte.llm.call` span already exports: operation, provider, model, tokens and cost. It had no prompt or completion text. Added on top: the opt-in `agento11y.record=true` and the two recommended grouping keys, `gen_ai.conversation.id` and `gen_ai.agent.name`.
- **Read-back:** from Tempo, and from the Agent Observability app's own query API.
- **Cost:** under USD 0.01, a single span on the free tier. No LLM call was made.

## Answers

| # | Question | Answer |
| :-- | :-- | :-- |
| 1 | Does a metadata-only span appear as a generation with tokens and cost? | **Yes** (`F-107`), in about a minute. It shows the model, provider, agent, 680/120 tokens and the trace ID. Grafana prices the call itself from its own rate card: 128 micro-USD, the `F-005` rate. Our `gen_ai.usage.cost` is not used. |
| 2 | Can the eval report's read-back work without Langfuse? | **Yes, with a dedicated service account.** `POST .../resources/query/conversations/search` and `GET .../query/conversations/<id>` list the generations. They need `grafana-agento11y-app.conversations:read`; our Viewer token gets 403. This search is the app's own: the public API reference documents only saved conversations (bookmarks) and experiments, with no read path for unsaved conversations (re-checked against all reference pages, `F-106`). So it may change. Owner decision: the gate is a Tempo TraceQL count (documented, existing read path), and the search is information only. |
| 3 | Are operator decisions (ADR-0032) visible next to the generation? | **Through the trace.** Each generation carries its `trace_id`; the decision is already a trace event in Tempo. Langfuse scores were already superseded (ADR-0032), so nothing is lost. Agent Observability also has annotations and a scores export API if we want them later. |
| 4 | Is every Free limit a hard stop, with no payment method? | **Generations: yes**, 30k a month, a hard limit, no credit card. **Evaluation and guard tokens: unknown** whether Free hard-stops them. We avoid that pool by configuring no LLM-judge evaluators and no guards (they would also need message content). Our volume is about 108 generations per eval run plus a few per MVP session, far below 30k. |
| 5 | What do we lose from Langfuse? | (a) The v2 observations read-back (`F-092`): replaced by answer 2. (b) Eval-run text (OBS-4, tokenized prompt and completion): Grafana stores it only if we send `gen_ai.input.messages` / `gen_ai.output.messages`. Owner decision: keep it, for evaluation runs only. The data is synthetic, so it is safe in the repo and in Grafana; the vendor copy is for review in the UI. (c) The Langfuse trace links on the Grafana dashboard (`F-095`): replaced by the native app. (d) Langfuse's model price definitions: Grafana's rate card matched `F-005`. |
| 6 | Can we keep the data rule (metadata only; tokenized text only for synthetic eval runs)? | **Yes.** Message content is optional, and the probe sent none. Embeddings and raw provider artifacts are off by default. |

## Gaps that stay open

- **The read API is not in the public reference.** The migration must pin it to tests and keep the Tempo count as a fallback.
- **Whether Free hard-stops evaluation and guard tokens is unknown.** We use no evaluators or guards that draw on that pool.
- **One vendor for everything.** A Grafana outage hides both the APM data and the generations. The engine's own ledger (proposal budget, gate ledger) stays the source of truth for money, so telemetry loss never changes behavior (ADR-0029).

## Decision

Adopted in three small steps (ADR-0036, accepted by the owner 2026-11-29):

1. **Dual export.** The engine adds the three keys to its generation span. Generations go to both vendors for one deploy.
2. **Eval runs move to Grafana**, with tokenized text in `gen_ai.input.messages` / `gen_ai.output.messages`. Read-back is gated by Tempo, with the conversation search as information, using a dedicated read service account. There are no LLM judges and no guards. Billing reconciliation then sees eval spend in the same place.
3. **Remove Langfuse.** Take out the exporter, the relay, the keys, the dashboard links and the Langfuse rows from the docs, after one green eval and one MVP session on Grafana alone.
