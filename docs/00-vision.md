# Vision

Status: living document. Change it by pull request. Numbers marked "target" are not tested yet.

## One sentence

Add an agentic AI layer on top of an existing, mature e-commerce/ERP system, to fix real business pain points, without rebuilding that system.

## Context

The business already runs a stable e-commerce and ERP system. We use **Odoo Community** with its demo data as a realistic stand-in. This is the "as-is" system. We treat it as a black box and as the system of record.

Odoo version, licence, and what the demo data contains are facts to verify (see [facts-register.md](facts-register.md), spike S1).

## Pain points (as-is)

1. **Static offers.** Every customer sees the same offers. No segmentation.
2. **Abandoned carts.** No smart, personal follow-up. The draft claims Odoo has a generic reminder email; this is unverified (F-003) and must be checked in S1 before we use it as the baseline to beat.
3. **Churn and cold start.** No next-best-action based on RFM (recency, frequency, monetary) or CLV (customer lifetime value).
4. **Slow campaigns.** Marketing spends a long time matching slow-moving products to customer segments.

## Goals

- Business goal (target, untested): raise CSAT from 60% to 80% with personal, timely contact.
- Safety goal: 0% breaches of the discount cap and margin rules. This is enforced in code, not by the model.
- Cost goal (unverified planning target): investigate an MVP on one budget VPS without a GPU. The draft's 4-vCPU / 8-GB size and approximately USD 10/month price are not confirmed; measure capacity in S1 and verify current prices before choosing a host ([capacity estimate](architecture/capacity-cost-estimate.md), F-012, F-014).
- Sovereignty goal: keep the LLM layer provider-neutral. Azure OpenAI is a candidate for a future GCC-resident deployment, but model and regional availability are unverified (F-006; evaluate in S2).

### Quality targets (target, untested)

| Target | Value | Note |
| :-- | :-- | :-- |
| Availability | 99.8% | MVP target on one VPS. Must be re-checked against the real design. |
| P95 latency, hybrid search API | under 500 ms | Excludes LLM generation. |
| P50 latency, precomputed features | under 100 ms | |
| Peak throughput | 1000 RPS | Blueprint number. Likely not realistic on one VPS. Re-evaluate before MVP. |
| Discount cap breaches | 0% | Hard gate in code and CI. |
| Retrieval Recall@5 | Draft target: at least 90% | Provisional and unmeasured; set the release gate after the S3 benchmark. |

## Non-goals

- Refunds and returns management.
- Rebuilding Odoo, the shop, or payment.
- Heavy streaming stack (Kafka, Flink, Debezium, Airflow) in running code. It is documented as the to-be design only.
- Paid WhatsApp Business setup in the POC.

## Approach

- **POC first.** One vertical slice: abandoned cart, then agent, then a policy-grounded message sent by Telegram and email.
- **MVP second.** One AWS host (ECS on EC2) behind CloudFront, with Cognito and S3, and no custom domain (ADR-0019, ADR-0020, ADR-0024). WhatsApp, the operator UI and churn next-best-action are Tier 3 of the MVP. An operator starts each proposal and send (ADR-0039).
- **Architecture.** A modular monolith (API + worker) next to Odoo. Hexagonal inside. See ADR-0002.
- **Data.** Odoo's database is read-only for us. The AI engine has its own database. See ADR-0001.
- **Language.** Documents are in English. Arabic is required for customer-facing UI, messages, and test data. Arabic RTL support is not negotiable. See ADR-0008.
- **Process.** Spec-driven, mechanical gates, full traceability. See [process.md](process.md).

## Roadmap

See [STATUS.md](STATUS.md) for the live checklist. Phases: 0 repo foundation, 1 spikes, 2 POC, 3 POC exit review and MVP plan, 4 cloud MVP (Tiers 1 to 3). After the MVP: Tier 4, agentic expansion.

## Acknowledgement

See [ACKNOWLEDGEMENTS.md](../ACKNOWLEDGEMENTS.md). Special thanks to Eng. Sameh Amin (https://github.com/samehamin), the course instructor.
