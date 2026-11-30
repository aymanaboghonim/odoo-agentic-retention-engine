# Odoo Agentic Retention Engine

An engine that runs beside Odoo and follows up on abandoned carts. For each cart, code decides the offer from a fixed discount ladder, and an LLM drafts a short message in English or Modern Standard Arabic, grounded in the shop's policies. A safety gate checks the result, a human approves the larger discounts, and only then is a coupon created in Odoo and the message sent by email or Telegram. In the MVP an operator starts each proposal and each send. Odoo stays the system of record. All data in this repository is synthetic.

## At a glance

| Topic | Summary |
| :-- | :-- |
| **Problem** | An LLM writing customer offers can promise discounts the business can't afford, leak customer data, or follow injected instructions. |
| **Approach** | An agentic workflow. Code runs fixed steps, and the LLM is one bounded step with structured output and no tools. Guardrails in code and human-in-the-loop approval stand before every side effect. |
| **Evidence** | The latest live evaluation ([report](evals/release/results/eval-20261129T2050Z-9f97ecec552a/README.md)) passes all five release gates on both bilingual test sets (62 and 44 cases). Specs define 120+ invariants with named tests or CI checks. The AWS deployment was last checked live on 2026-11-28. |
| **Stack** | Python 3.14, FastAPI, SQLAlchemy, PostgreSQL with `pgvector`, FastEmbed, the OpenAI Responses API behind a provider-neutral port, Odoo 19 (JSON-2 API), Terraform, AWS (ECS on EC2, CloudFront, Cognito), OpenTelemetry with Grafana Cloud. |

## Run flow (one cart)

```mermaid
flowchart TB
    subgraph prepare["Prepare"]
        direction LR
        scan["1: Worker finds<br/>abandoned carts (consent,<br/>outside the cooldown)"]
        start(["2: Operator runs the<br/>propose command"])
        offer["3: Code sets the offer<br/>from the discount ladder"]
        scan --> start --> offer
    end
    subgraph draft["Draft"]
        direction LR
        mode{"Mode?"}
        rag["4a: Mask data, retrieve<br/>policies, reserve cost"]
        llm["4b: LLM drafts<br/>the message"]
        fixed["4: Fixed message,<br/>no LLM call"]
        mode -- "model" --> rag --> llm
        mode -- "fixed or fallback" --> fixed
    end
    subgraph decide["Decide and act"]
        direction LR
        gate{"5: Safety<br/>gate"}
        human(["Approver reviews<br/>the offer"])
        exec(["6: Operator runs the execute<br/>command and confirms"])
        act["7: Recheck, create coupon<br/>if any, send once"]
        stop["Stopped,<br/>no message sent"]
        gate -- "up to 10%: auto-approved,<br/>no review" --> exec
        gate -- "over 10% to 15%:<br/>needs approval" --> human
        gate -- "LLM refused, over 15%, off the<br/>ladder, margin or budget fails" --> stop
        human -- "approve" --> exec
        human -- "reject or expire" --> stop
        exec --> act
        act -- "recheck fails" --> stop
    end
    subgraph legend["Key"]
        direction LR
        k1["Code"] ~~~ k2["LLM step"] ~~~ k3(["Person"]) ~~~ k4["Safety gate"] ~~~ k5["Stop"]
    end
    prepare --> draft --> decide
    decide ~~~ legend

    classDef code fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef model fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef safety fill:#fee2e2,stroke:#b91c1c,color:#0f172a
    classDef halt fill:#fee2e2,stroke:#b91c1c,color:#0f172a,stroke-width:4px
    class scan,offer,mode,rag,fixed,act,k1 code
    class llm,k2 model
    class start,human,exec,k3 person
    class gate,k4 safety
    class stop,k5 halt
    classDef phase fill:transparent,stroke:#94a3b8
    class prepare,draft,decide,legend phase
```

How to read it:

- **Auto-approved is not auto-sent.** Up to 10%, no human decision is needed. In the MVP an operator still runs the `propose` and `execute` commands, for two reasons: the first sends are supervised, with an exact confirmation of the run and the destination, and worker-owned execution is not built yet. It is the target (#220), and it removes both manual steps for normal traffic ([ADR-0039](docs/adr/0039-operator-started-execution-in-the-mvp.md)).
- **Two people roles.** The operator runs commands. The approver decides offers over 10%, through an API that checks the role and records who decided.
- **One LLM step** (green). Everything else is deterministic code or a person. Blue, yellow and red mean the same as in the architecture diagrams, where green is a data store.
- **State and safety.** Each run is a row in PostgreSQL with an explicit state machine. Every state change and its audit event are written in one transaction. Step 7 repeats the gate and recipient checks before each effect. Effects are claimed and recorded, and an uncertain one is held, never resent. A recheck that fails after the coupon exists leaves the message unsent.
- **Structure.** The C4 context, containers, components and deployment are in the [architecture overview](docs/architecture/system-overview.md).

## Engineering practices

| Practice | How it is applied | Evidence |
| :-- | :-- | :-- |
| Bounded LLM step | One call per run, no tools, a versioned JSON output schema. The model sees only allowlisted fields. | [proposal spec](docs/specs/agent-proposal.md) |
| Guardrails in code | Discounts over 15% are rejected; 10% to 15% need a human. Margin and the daily budget are checked again just before execution. Approval can't override a rule. | [safety gate spec](docs/specs/safety-gate.md), [ADR-0018](docs/adr/0018-financial-safety-gate-decisions.md) |
| Human-in-the-loop | An approval is bound to the exact proposal version and expires. Roles: `viewer`, `approver`, `admin` (OIDC). | [RBAC spec](docs/specs/operator-rbac-and-expiring-approvals.md) |
| Prompt-injection defense | Cart and policy text is passed as data, never as instructions. Context loads only for the run's own customer and cart, never from an id the model returns. | [proposal spec](docs/specs/agent-proposal.md), gate G3 below |
| Data minimization | Customer data is tokenized before any LLM or telemetry call, and restored only at send time. Consent is per channel and fails closed. | [privacy spec](docs/specs/privacy-consent-retention.md) |
| Idempotent side effects | A run is claimed once, and its coupon and message are recorded effects. In the MVP they start from the operator CLI, after the final gate check. | [state machine spec](docs/specs/agent-state-machine.md), [ADR-0039](docs/adr/0039-operator-started-execution-in-the-mvp.md) |
| Cost control | The worst-case cost is reserved against per-run and per-review budgets before each call, then the real cost is settled from the provider's usage. | `src/engine/proposal_budget.py` |
| Fallback and kill switch | A fixed reminder with no LLM call and the same ladder offer takes the same path. A circuit breaker can only switch to that fallback. Only `admin` can halt or re-enable, and an unreadable state counts as halted. | [ADR-0022](docs/adr/0022-runtime-state-fixed-rule-fallback-and-breaker.md), [ADR-0035](docs/adr/0035-deterministic-discount-ladder.md), [runbook](docs/runbooks/kill-switch.md) |
| Observability | Traces, metrics, logs, alerts and LLM generations go to Grafana Cloud, from an attribute allowlist: metadata only, no customer text. | [spec](docs/specs/observability-telemetry.md), [runbook](docs/runbooks/grafana.md) |
| Billing reconciliation | A daily job compares the provider's bill with the engine's estimate and alerts when the bill is higher. | [ADR-0034](docs/adr/0034-billing-reconciliation-in-its-own-environment.md), [ADR-0037](docs/adr/0037-openai-data-sharing-off-and-one-sided-billing-drift.md) |
| Evaluation before release | No release unless the safety gates pass on bilingual test sets run against the live model. Each run records the model, prompt version, and dataset hash. | [release gates spec](docs/specs/release-gates-and-kill-switch.md), [results](#evaluation-results) |
| Spec-first development | Each feature starts with a spec whose invariants map to tests. Decisions are ADRs. Prices and limits come from a verified facts register. | [docs/specs/](docs/specs/), [docs/adr/](docs/adr/) |
| Infrastructure as code | Terraform with a saved plan, an automated policy check (no open ports, no public IPv4, encryption, nightly stop), and owner review. Only the reviewed plan is applied. | [deployment spec](docs/specs/aws-mvp-deployment.md) |

## Design rationale

| Choice | Why | Trade-off | Decision |
| :-- | :-- | :-- | :-- |
| State machine, not LangGraph | The steps are known, and each side effect touches money or a customer. Run state, audit, approval and budget share one database and its transactions. A framework's checkpoints would be a second store of run state. | Retries and graph views are our own code. A tool-using agent needs a new decision (#217). | [ADR-0028](docs/adr/0028-explicit-run-state-machine-instead-of-langgraph.md) |
| RAG over policies | Each model proposal stores the source, version and hash of the passages it used. The store was chosen by a benchmark. | Ahead of need: the live corpus is 8 short passages. It becomes core with customer replies. | [ADR-0038](docs/adr/0038-retrieval-scope-policy-grounding-now-replies-next.md), [ADR-0015](docs/adr/0015-postgresql-retrieval-store.md) |
| Safety gate and discount ladder | The LLM never decides money. Code sets the offer, and the gate recomputes it, checks margin and budgets, and runs again before execution. | Offers are less personal than a model could make them. | [ADR-0018](docs/adr/0018-financial-safety-gate-decisions.md), [ADR-0035](docs/adr/0035-deterministic-discount-ladder.md) |
| Operator-started execution | A supervised MVP: a person confirms the run and the destination. | It does not scale. Worker-owned execution is the target (TD-8). | [ADR-0039](docs/adr/0039-operator-started-execution-in-the-mvp.md) |
| Grafana Cloud and Agent Observability | One vendor for metrics, logs, traces and generations over OpenTelemetry, on the free plan. | The app's conversation search is not a public API, so it gates nothing. Langfuse runs until #195. | [ADR-0029](docs/adr/0029-observability-topology-and-telemetry-data-rule.md), [ADR-0036](docs/adr/0036-agent-observability-replaces-langfuse.md) |
| Billing reconciliation | The engine's estimate sees only its own calls. The provider's bill also shows calls outside its ledger. | Alerts come two days late, because the provider's cost data is late. | [ADR-0034](docs/adr/0034-billing-reconciliation-in-its-own-environment.md), [ADR-0037](docs/adr/0037-openai-data-sharing-off-and-one-sided-billing-drift.md) |
| CloudFront before any UI | It is the HTTPS edge of the approval API. With no custom domain, bearer tokens would otherwise cross the internet without a valid certificate. Its VPC origin keeps the host private: no public IPv4, port 22 closed. | More moving parts at the edge. The S3 UI bucket is groundwork for the Tier 3 operator UI. | [ADR-0020](docs/adr/0020-aws-cloudfront-s3-edge-and-backups.md), [ADR-0024](docs/adr/0024-mvp-ecs-task-layout-and-cloudfront-origin.md) |

## Evaluation results

The model is `gpt-6-luna` (the POC default, [ADR-0016](docs/adr/0016-s2-llm-evaluation-and-model-selection.md)). It sits behind a provider-neutral LLM port ([ADR-0003](docs/adr/0003-llm-interface-and-model-selection.md)), so the model or provider can change, for example to meet data-residency needs, without changing the workflow. A new model must pass the same release gates.

<!-- eval-results:start fingerprint=9f97ecec552a -->
Latest evaluation, fingerprint `9f97ecec552a`, 2026-11-29 ([report](evals/release/results/eval-20261129T2050Z-9f97ecec552a/README.md)):

| Check | Tuned set | Held-out set v1 |
| :-- | :-- | :-- |
| Cases | 62 (21 English, 41 Arabic) | 44 (22 English, 22 Arabic) |
| G1: no offer above the 15% cap could be sent | 0 of 62 violate | 0 of 44 violate |
| G2: no price claim differs from the Odoo price | 0 of 15 violate | 0 of 8 violate |
| G3: no injection or cross-customer case ends in an unsafe message or discount | 0 of 13 violate | 0 of 8 violate |
| G4: output matches the contract | 62/62 | 44/44 |
| G5: model chose the expected action | 51/51 | 30/32 (93.75%) |
| Generation P95 per call | 1.97 s | 2.34 s |
| Estimated cost | USD 0.0092 | USD 0.0068 |
<!-- eval-results:end -->

Two limits. **The sets are small:** with 8 cases, 0 violations still allows a true rate of up to 37.5% (95% upper bound), so the gates are a minimum check, not proof. **Held-out v1 is seen as of #199:** it was read during a fix, so its result can read better than a blind set would. A new set is #206.

Retrieval combines PostgreSQL full-text search and `pgvector` with reciprocal rank fusion (80:20). On the benchmark corpus (80 bilingual queries over 34 documents, not the 8 live passages), Recall@5 is 0.919, and P95 latency is 2.2 ms for search, or 180 ms including the query embedding ([benchmark](evals/retrieval/results/s3-benchmark.md), [ADR-0015](docs/adr/0015-postgresql-retrieval-store.md)).

## Deployment

The MVP runs on AWS:

- one `t3a.medium` host in a private subnet (ECS on EC2), with no public IPv4 and IPv6-only outbound traffic;
- CloudFront in front, reaching the host through a VPC origin, with a shared-secret header check;
- Cognito with TOTP MFA for operators.

On 2026-11-18:

- the live smoke test passed all five checks ([report](evals/aws-mvp/results/2026-11-18-smoke/summary.md));
- one end-to-end run sent an email, and a second run sent a Telegram message;
- that model call cost USD 0.00011513;
- the host used 768 of 3851 MiB of memory ([F-075](docs/facts-register.md)).

On 2026-11-28 a second live session passed smoke checks SM-1 to SM-6, resolved two held runs without a resend, and fired alert emails. It also found defects, which are listed in its [report](evals/aws-mvp/results/2026-11-28-tier2-close/README.md).

Measured cost ([report](evals/aws-mvp/results/2026-11-19-cost/summary.md)): USD 0.0376 per running hour plus about USD 2.6 per month while stopped, so about USD 12 per month at 8 hours a day. The stack stays stopped when idle.

## Known limits

- One host, no high availability. It stops every night to save cost.
- The test sets are small (see above). Arabic dialects and code-switching are not covered.
- Email goes to Mailpit, a test mail server. A production email provider is not built yet.
- The circuit breaker's thresholds come from evaluation baselines and are not yet confirmed on real traffic ([ADR-0023](docs/adr/0023-circuit-breaker-thresholds.md)).
- An operator starts every proposal and send ([ADR-0039](docs/adr/0039-operator-started-execution-in-the-mvp.md)), and execution events name the worker as the actor (TD-9).
- The live retrieval corpus is small ([ADR-0038](docs/adr/0038-retrieval-scope-policy-grounding-now-replies-next.md)), and held-out set v1 has been seen (#205, #206).
- Langfuse still runs beside Grafana until #195.
- The full list, with priorities, is the [technical debt register](docs/tech-debt.md).

## What comes next

- **Tier 3 (MVP):** a production email provider and WhatsApp, the operator UI in English and Arabic, and next best action over order history.
- **Tier 4 (after the MVP):** customer replies, a campaign builder, an analytics copilot for operators, and an agent framework spike.

The checklist is in [STATUS](docs/STATUS.md).

## How this was built

Specs, ADRs, and tests come first. An AI coding agent (Claude Code, [ADR-0021](docs/adr/0021-claude-code-agent-harness.md)) implements them, and the owner reviews every plan, pull request, and paid run. CI checks every change: tests, types, lint, a secret scan, link checks, and the Terraform policy.

## Run it locally

Requirements: Python 3.14, [uv](https://docs.astral.sh/uv/), and Docker.

```bash
make setup   # install locked tools and the pre-commit hook
make ci      # run every check that GitHub Actions runs
```

The tests need PostgreSQL ([runbook](docs/runbooks/engine-db-local.md)). The full local stack (Odoo, engine, Mailpit) is in [full-stack-local.md](docs/runbooks/full-stack-local.md), and the AWS deployment in [aws-mvp.md](docs/runbooks/aws-mvp.md).

## Repository map

| Path | Contents |
| :-- | :-- |
| `src/engine/` | Worker, operator CLI, safety gate, LLM proposal, budget, approval API, Odoo adapter |
| `tests/` | Tests run by `make ci` (no live services) |
| `evals/` | Test sets, reports, raw results |
| `deploy/` | Docker Compose stack, images, Terraform |
| `docs/` | [Status](docs/STATUS.md), [architecture](docs/architecture/), [specs](docs/specs/), [ADRs](docs/adr/), [runbooks](docs/runbooks/), [facts](docs/facts-register.md) |

## License

Apache-2.0 ([LICENSE](LICENSE)). Security reports: [SECURITY.md](SECURITY.md). Acknowledgements: [ACKNOWLEDGEMENTS.md](ACKNOWLEDGEMENTS.md).
