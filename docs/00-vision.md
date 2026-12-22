# Vision

Status: living document. Change it by pull request. Numbers marked "target" are not tested yet.

## One sentence

Add an agentic AI layer on top of an existing, mature e-commerce/ERP system, to fix real business pain points, without rebuilding that system.

## Context

The business already runs a stable e-commerce and ERP system. We use **Odoo Community** with its demo data as a realistic stand-in. This is the "as-is" system. We treat it as a black box and as the system of record.

Odoo version, licence, and what the demo data contains are facts to verify (see [facts-register.md](facts-register.md), spike S1).

## Pain points (as-is)

1. **Static offers.** Every customer sees the same offers. No segmentation.
2. **Abandoned carts.** No smart, personal follow-up. Odoo 19 Community has a reminder, off by default. With its default settings it adds no offer, and it checks neither the mail blacklist nor how often a customer is contacted ([F-111](facts-register.md)). Enterprise adds Marketing Automation, which was not tested ([F-112](facts-register.md)).
3. **Churn and cold start.** No next-best-action based on RFM (recency, frequency, monetary) or CLV (customer lifetime value).
4. **Slow campaigns.** Marketing spends a long time matching slow-moving products to customer segments.

## Goals

- Business goal (aspiration, not measured): raise customer satisfaction with personal, timely contact. The original target was CSAT from 60% to 80%; nothing in the MVP measures CSAT.
- Safety goal: 0% breaches of the discount cap and margin rules. This is enforced in code, not by the model.
- Cost goal: an MVP on one host without a GPU, with a target of at most USD 13 a month under scheduled uptime ([ADR-0019](adr/0019-aws-ecs-on-ec2-cloud-runtime.md)). Measured: about USD 2.6 a month stopped and USD 0.0376 per running hour, so about USD 12 at 8 hours a day (F-076).
- Sovereignty goal: keep the LLM layer provider-neutral. Azure OpenAI is a candidate for a future GCC-resident deployment, but model and regional availability are unverified (F-006).

### Quality targets

| Target | Value | Status |
| :-- | :-- | :-- |
| Availability | None for the MVP | One host, stopped every night. The original 99.8% needs a highly available design. |
| P95 latency, retrieval step with query embedding | under 500 ms | Measured 180 ms on the benchmark corpus (34 documents, [report](../evals/retrieval/results/s3-benchmark.md)). Excludes LLM generation. |
| P50 latency, precomputed features | under 100 ms | Not built. Belongs to the Tier 3 next-best-action slice. |
| Throughput | None for the MVP | Set a target after the worker's first live runs (#253). |
| Discount cap breaches | 0% | Enforced in code and tested (SG-1), and checked by release gate G1 on every live evaluation. |
| Retrieval Recall@5 | at least 90% | Measured 0.919 on the benchmark corpus. The release gate is set when the live corpus grows ([ADR-0038](adr/0038-retrieval-scope-policy-grounding-now-replies-next.md)). |

## Non-goals

- Refunds and returns management.
- Rebuilding Odoo, the shop, or payment.
- Heavy streaming stack (Kafka, Flink, Debezium, Airflow) in running code. It is documented as the to-be design only.
- Paid WhatsApp Business setup before Tier 4.

## Approach

- **Done: POC.** One vertical slice: abandoned cart, then agent, then a policy-grounded message sent by Telegram and email.
- **Now: cloud MVP.** One AWS host (ECS on EC2) behind CloudFront, with Cognito and S3, and no custom domain (ADR-0019, ADR-0020, ADR-0024). An operator starts each proposal and send until the worker's live check passes (ADR-0041, #253).
- **Next: Tier 3.** A small operator UI, a recommender and churn next-best-action.
- **Then: Tier 4, expansion.** A production email provider, WhatsApp, customer replies, a campaign builder, an analytics copilot and an agent framework spike.
- **Architecture.** A modular monolith (API, worker, operator CLI) next to Odoo. Ports and adapters inside (ADR-0002); CI checks the main import boundaries (BND-1 to BND-5).
- **Data.** Odoo's database is read-only for us. The AI engine has its own database. See ADR-0001.
- **Language.** Documents are in English. Arabic is required for customer-facing UI, messages, and test data. Arabic RTL support is not negotiable. See ADR-0008.
- **Process.** Spec-driven, mechanical gates, full traceability. See [process.md](process.md).

## Roadmap

See [STATUS.md](STATUS.md) for the live checklist. Phases: 0 repo foundation, 1 spikes, 2 POC, 3 POC exit review and MVP plan, 4 cloud MVP (Tiers 1 and 2). After the MVP: Tier 3, operator UI and recommender; Tier 4, channels and agentic expansion.

## Acknowledgement

See [ACKNOWLEDGEMENTS.md](../ACKNOWLEDGEMENTS.md). Special thanks to Eng. Sameh Amin (https://github.com/samehamin), the course instructor.
