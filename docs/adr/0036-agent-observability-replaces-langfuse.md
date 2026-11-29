# ADR-0036: Grafana Agent Observability replaces Langfuse Cloud

- Status: accepted (owner, 2026-11-29)
- Date: 2026-11-29
- Issue: #190 ([spike report](../spikes/2026-11-29-agent-observability.md))
- Supersedes in part:
  - [ADR-0029](0029-observability-topology-and-telemetry-data-rule.md) decision 4 (Langfuse Cloud US, and the relay for the MVP host);
  - its decision 6, only "Langfuse" (the no-payment-method rule stays for Grafana);
  - [ADR-0031](0031-live-evaluation-workflow-and-fingerprint-deploy-gate.md), only the Langfuse read-back of evaluation runs.

  The data rule (ADR-0029 decision 5: metadata only, tokenized text only for synthetic evaluation runs) stays. Only the vendor that receives it changes.

## Context

We export to two vendors: Grafana Cloud gets traces, metrics and logs, and Langfuse Cloud gets generations. Langfuse is IPv4-only, so the IPv6-only MVP host reaches it through a CloudFront relay (`F-078`, `F-089`). Evaluation runs export to Langfuse only, so their spend is outside the Grafana estimate (#130).

Grafana Cloud's Agent Observability has been GA since 2026-07-30 and accepts plain OpenTelemetry generation spans on the stack's normal OTLP gateway (`F-106`). The #190 probe showed that a metadata-only span shaped like the engine's appears as a generation (`F-107`):

- it lists the model, provider, agent, tokens and trace ID;
- Grafana prices it from its own rate card, which matched `F-005`.

The Free plan has a hard limit of 30k generations a month and needs no card. Our volume is about 108 generations per evaluation run, plus a few per MVP session.

## Decision

1. **One vendor.** Generations go to Grafana Agent Observability through the existing Grafana OTLP exporter. The engine adds three allowlisted keys to its generation span: the opt-in `agento11y.record=true`, `gen_ai.conversation.id` (the run ID) and `gen_ai.agent.name`.
2. **Three steps, each its own issue:**
   - **Dual export.** Generations go to both vendors for one deploy and one evaluation.
   - **Evaluation runs move to Grafana.** The workflow exports to Grafana and reads back from there.
   - **Remove Langfuse.** This covers the exporter, the CloudFront relay, the keys and environment secrets, the dashboard links (`F-095`) and the Langfuse rows in the docs. It happens after one green evaluation and one MVP session on Grafana alone.
3. **Read-back gate: Tempo.** The evaluation report's read-back status comes from a TraceQL count in Tempo, which is documented and uses the existing read path.
   - **Extra check:** the app's conversation search (`/api/plugins/grafana-agento11y-app/resources/query/conversations/search`). It is shown next to the Tempo count as information, and its failure is only a warning. The public API reference documents no read path for unsaved conversations; it has only saved conversations and experiments (`F-106`).
   - **Service account:** the read-back uses its own token, limited to conversation read where the plan allows it. The Viewer token gets 403 (`F-107`).
4. **Evaluation text moves with it (owner, 2026-11-29).**
   - **Format:** evaluation runs send their tokenized prompt and completion as `gen_ai.input.messages` / `gen_ai.output.messages`.
   - **Scope:** only with `TELEMETRY_EVAL_TEXT=YES`, on a synthetic dataset; ERP mode refuses it at startup (OBS-4 stays).
   - **Checks:** the exporter's PII rescan covers the new keys.
   - **The repo report stays the record** (`raw.json`). The data is synthetic, so it is safe in both places; the vendor copy is for review in the UI.
5. **No LLM-judge evaluators and no guards.** Whether the Free plan hard-stops their shared token pool is unknown (`F-106`), and they would send text to a judge run by Grafana. Our safety checks stay the deterministic gate and the repo's gates G1–G5.
6. **Never add a payment method to Grafana** (unchanged).

## Alternatives

- **Keep Langfuse.** No migration work, but we keep two vendors, two key sets and the relay. Rejected.
- **Dual export forever.** Lower risk from the undocumented search, but we keep the relay and two vendors. Rejected: the Tempo gate removes that risk.
- **Metadata only for evaluation runs.** Less code, and the text stays readable in the repo. The owner chose to keep production-like UI review of evaluation runs instead.
- **The Agent Observability SDK (`agento11y`).** Not needed for OpenTelemetry ingest, and it would add dependencies (`F-106`). Rejected.

## Consequences

- One telemetry vendor, one key set, and no CloudFront relay for telemetry. Evaluation spend shows in Grafana next to MVP spend.
- A Grafana outage hides APM data and generations together. The engine's own ledgers stay the source of truth for money and behavior, so telemetry loss never changes a decision (ADR-0029).
- The conversation search may change without notice. It never gates anything.
- Follow-up issues: dual export; evaluation runs on Grafana with text and Tempo read-back; Langfuse removal.
