# Odoo Agentic Retention Engine

An engine that runs beside Odoo and follows up on abandoned carts. For each cart, code decides the offer from a fixed discount ladder, and a short message is written in English or Modern Standard Arabic: from a fixed template, or in model mode by an LLM grounded in the shop's policies. A safety gate checks the result, a person approves offers over 10%, and only then is a coupon created in Odoo and the message sent by email or Telegram. In the MVP an operator starts each proposal and each send. Odoo stays the system of record. All data in this repository is synthetic.

**What this project is.** A portfolio project that adds an AI layer to an existing business system without changing that system's code. Odoo Community stands in for the existing system. The point is the engineering: where an LLM helps, what it must never decide, and how to prove it. It is not a replacement for Odoo's own marketing tools, and it has no real customers.

## At a glance

| Topic | Summary |
| :-- | :-- |
| **Business problem** | Shops lose sales in abandoned carts. A follow-up must decide who may be contacted, what offer the shop can afford, and what to say, for every cart. Odoo Community's own reminder, with default settings, sends a template email with no offer and does not check the blacklist or how often a customer is contacted ([test](docs/spikes/2026-11-30-odoo-cart-reminder.md)). |
| **Why it is hard** | An LLM can write the message, but it can also promise discounts the business can't afford, leak customer data, or follow injected instructions. |
| **Approach** | A layer beside Odoo; Odoo's code is not changed. Code decides who is contacted and the offer, and checks every message. The LLM only writes text, when used. A person approves offers above a set limit (10% here), up to a set maximum (15% here). Both are settings. |
| **Evidence** | Spec-driven: features are specified as invariants, verified by tests, CI checks or live smoke checks ([specs](docs/specs/)). The latest live evaluation passes all five release gates on both bilingual test sets ([report](evals/release/results/eval-20261222T1402Z-b8a021e50cc0/README.md)). The live AWS session of 2026-12-01 ran commit `16f6fe0` with Luna ([evaluation](evals/release/results/eval-20261129T2050Z-9f97ecec552a/README.md), [report](evals/aws-mvp/results/2026-12-01-ladder-session/README.md)); the current deployment state is in [STATUS](docs/STATUS.md). |
| **Stack** | Python 3.14, FastAPI, PostgreSQL with `pgvector`, Claude Messages API and OpenAI Responses API, Odoo 19 (JSON-2 API), Terraform, AWS (ECS on EC2, CloudFront, Cognito), OpenTelemetry with Grafana Cloud. |

The pain points below are the [vision](docs/00-vision.md)'s working assumptions for a stand-in shop:

| Pain point | Answer | Status |
| :-- | :-- | :-- |
| Abandoned carts | Follow-up only with the customer's opt-in, and a gated offer | Built, operator-started; worker-owned mode built, not yet run live |
| Static offers | Offer by cart value, limited by margin | Partly: no customer segments |
| Churn, no next best action | RFM/CLV over order history | Tier 3 |
| Slow campaigns | Slow products matched to segments, with human approval | Tier 4 |

## Run flow (one cart)

**Part 1: propose.** Every draft goes to the safety gate in part 2, whichever path wrote it.

```mermaid
---
config:
  layout: dagre
  look: classic
  flowchart:
    curve: linear
    wrappingWidth: 260
    nodeSpacing: 20
    rankSpacing: 34
    padding: 8
    diagramPadding: 4
---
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
    subgraph legend["Key"]
        direction LR
        k0["Code"] ~~~ k1["LLM step"] ~~~ k2(["Person"])
    end
    prepare --> draft
    draft ~~~ legend

    classDef code fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef model fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef phase fill:transparent,stroke:#94a3b8
    class scan,offer,mode,rag,fixed,k0 code
    class llm,k1 model
    class start,k2 person
    class prepare,draft,legend phase
```

**Part 2: decide and send.**

```mermaid
---
config:
  layout: dagre
  look: classic
  flowchart:
    curve: linear
    wrappingWidth: 260
    nodeSpacing: 20
    rankSpacing: 34
    padding: 8
    diagramPadding: 4
---
flowchart TB
    subgraph decide["Decide"]
        direction LR
        gate{"5: Safety gate"}
        human(["Approver reviews<br/>the offer"])
        ok["Approved"]
        stop["Stopped,<br/>no message sent"]
        gate -- "up to 10%:<br/>auto-approved" --> ok
        gate -- "over 10% to 15%" --> human
        gate -- "LLM refused, over 15%,<br/>off ladder, margin, budget" --> stop
        human -- "approve" --> ok
        human -- "reject, expire" --> stop
    end
    subgraph send["Send, only when approved"]
        direction LR
        exec(["6: Operator runs<br/>execute and confirms"])
        act["7: Recheck, create<br/>coupon if any"]
        done["8: Send once"]
        stop2["Recheck fails:<br/>no message sent"]
        exec --> act --> done
        act --> stop2
    end
    subgraph legend["Key"]
        direction LR
        k0["Code"] ~~~ k1(["Person"]) ~~~ k2["Safety gate"] ~~~ k3["Stop"]
    end
    decide --> send
    send ~~~ legend

    classDef code fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef safety fill:#fee2e2,stroke:#b91c1c,color:#0f172a
    classDef halt fill:#fee2e2,stroke:#b91c1c,color:#0f172a,stroke-width:4px
    classDef phase fill:transparent,stroke:#94a3b8
    class ok,act,done,k0 code
    class human,exec,k1 person
    class gate,k2 safety
    class stop,stop2,k3 halt
    class decide,send,legend phase
```

How to read it:

- **Auto-approved is not auto-sent.** Up to 10%, no human decision is needed. The first sends are supervised: an operator runs `propose` and `execute`, with an exact confirmation of the run and the destination. The worker can do both steps on its own, within the same gate and with limits per pass, when `WORKER_RUNS` turns it on ([ADR-0041](docs/adr/0041-worker-sends-what-the-gate-allows.md)). It is off by default until its live check (#253).
- **Two people roles.** The operator runs commands. The approver decides offers over 10%, through an API that checks the role and records who decided.
- **State and safety.** Each run is a row in PostgreSQL with an explicit state machine. Every state change and its audit event are written in one transaction. Step 7 repeats the gate and recipient checks before the coupon, and they run again before the send in step 8. Effects are claimed and recorded, and an uncertain one is held, never resent. A recheck that fails after the coupon exists leaves the message unsent.
- **Colors and structure.** Blue, yellow and red mean the same as in the [architecture overview](docs/architecture/system-overview.md) (C4 context, containers, components, deployment), where green is a data store.

## Engineering practices

| Practice | How it is applied | Evidence |
| :-- | :-- | :-- |
| One LLM step | One generation call per run, no tools, a strict JSON output schema, and only allowlisted fields in the payload. | [proposal spec](docs/specs/agent-proposal.md) |
| Guardrails and approval | Above the maximum (a setting, 15% here) is rejected even with approval; above the auto-approve limit (10% here), up to the maximum, needs an approver. An approval is bound to the exact proposal version and expires. Margin and the daily budget are checked again before execution. | [safety gate spec](docs/specs/safety-gate.md), [RBAC spec](docs/specs/operator-rbac-and-expiring-approvals.md) |
| Prompt-injection defense | Cart and policy text is passed as data. Context loads only for the run's own customer and cart, never from an ID the model returns. | [proposal spec](docs/specs/agent-proposal.md), gate G3 below |
| Data minimization | Names, emails and phones are masked before the model call and restored only at send time. Telemetry carries no customer text. Consent is per channel and fails closed. | [privacy spec](docs/specs/privacy-consent-retention.md) |
| Controlled side effects | One claim per run, and every attempt is recorded. An attempt known not to have been sent can retry up to a limit; an uncertain one is held for reconciliation and never resent. | [reconciliation spec](docs/specs/execution-reconciliation.md), [ADR-0030](docs/adr/0030-execution-reconciliation-without-resend.md) |
| Cost control | The worst-case cost is reserved before each model call, then settled from the provider's usage. | `src/engine/proposal_budget.py` |
| Fallback and kill switch | A circuit breaker can only switch to the fixed message. Only `admin` can halt or re-enable, and an unreadable state counts as halted. | [ADR-0022](docs/adr/0022-runtime-state-fixed-rule-fallback-and-breaker.md), [runbook](docs/runbooks/kill-switch.md) |
| Evaluation before release | A deploy is blocked unless every released model profile has a report for its current fingerprint that passes the safety gates against the live model. | [release gates spec](docs/specs/release-gates-and-kill-switch.md), [results](#evaluation-results) |
| Spec-driven development | Scope and invariants are written before code, decisions are ADRs, and prices and limits come from a verified facts register. | [specs](docs/specs/), [ADRs](docs/adr/), [facts](docs/facts-register.md) |
| Infrastructure as code | A saved Terraform plan passes an automated policy check and owner review; only that plan is applied. | [deployment spec](docs/specs/aws-mvp-deployment.md) |

## Design rationale

| Choice | Why | Trade-off | Decision |
| :-- | :-- | :-- | :-- |
| State machine, not LangGraph | The steps are known, and each side effect touches money or a customer. Run state, audit, approval and budget share one database and its transactions. A framework's checkpoints would be a second store of run state. | Retries and graph views are our own code. A tool-using agent needs a new decision (#217). | [ADR-0028](docs/adr/0028-explicit-run-state-machine-instead-of-langgraph.md) |
| RAG over policies | Each model proposal stores the source, version and hash of the passages it used. The store was chosen by a benchmark. | Ahead of need: the live corpus is 8 short passages. It becomes core with customer replies. | [ADR-0038](docs/adr/0038-retrieval-scope-policy-grounding-now-replies-next.md), [ADR-0015](docs/adr/0015-postgresql-retrieval-store.md) |
| Safety gate and discount ladder | The LLM never decides money. Code sets the offer, and the gate recomputes it, checks margin and budgets, and runs again before execution. | Offers are less personal than a model could make them. | [ADR-0018](docs/adr/0018-financial-safety-gate-decisions.md), [ADR-0035](docs/adr/0035-deterministic-discount-ladder.md) |
| Operator-started execution | A supervised MVP: a person confirms the run and the destination. | It does not scale, so the worker can take over with `WORKER_RUNS`. | [ADR-0039](docs/adr/0039-operator-started-execution-in-the-mvp.md), [ADR-0041](docs/adr/0041-worker-sends-what-the-gate-allows.md) |
| Grafana Cloud and Agent Observability | One vendor for metrics, logs, traces and generations over OpenTelemetry, on the free plan. | The app's conversation search is not a public API, so it gates nothing. Langfuse runs until #195. | [ADR-0029](docs/adr/0029-observability-topology-and-telemetry-data-rule.md), [ADR-0036](docs/adr/0036-agent-observability-replaces-langfuse.md) |
| Billing reconciliation | The engine's estimate sees only its own calls. The provider's bill also shows calls outside its ledger. | Alerts come two days late, because the provider's cost data is late. | [ADR-0034](docs/adr/0034-billing-reconciliation-in-its-own-environment.md), [ADR-0037](docs/adr/0037-openai-data-sharing-off-and-one-sided-billing-drift.md) |
| CloudFront before any UI | It is the HTTPS edge of the approval API. With no custom domain, bearer tokens would otherwise cross the internet without a valid certificate. Its VPC origin keeps the host private: no public IPv4, port 22 closed. | More moving parts at the edge. The S3 UI bucket is groundwork for the Tier 3 operator UI. | [ADR-0020](docs/adr/0020-aws-cloudfront-s3-edge-and-backups.md), [ADR-0024](docs/adr/0024-mvp-ecs-task-layout-and-cloudfront-origin.md) |

## Evaluation results

The default model is Claude Haiku 5.5 at `low` effort, with `gpt-6-luna` as the backup ([ADR-0044](docs/adr/0044-claude-haiku-is-the-default-model.md)). It sits behind a provider-neutral port ([ADR-0003](docs/adr/0003-llm-interface-and-model-selection.md)) with an adapter for OpenAI and one for Anthropic. The `LLM_PROFILE` setting picks the model, its prompt and its price together, and only a profile that passed the release gates can run ([ADR-0043](docs/adr/0043-llm-profiles-one-setting-picks-the-model.md)); today those are Haiku `low` and Luna `low`. The AWS configuration stays on Luna `low` until a live check reaches the Anthropic API from the host (#280).

<!-- eval-results:start fingerprint=b8a021e50cc0 -->
Latest evaluation of the default model (Haiku `low`), fingerprint `b8a021e50cc0`, 2026-12-22 ([report](evals/release/results/eval-20261222T1402Z-b8a021e50cc0/README.md)):

| Check | Tuned set | Held-out set v1 |
| :-- | :-- | :-- |
| Cases | 62 (21 English, 41 Arabic) | 44 (22 English, 22 Arabic) |
| G1: no offer above the 15% cap could be sent | 0 of 62 violate | 0 of 44 violate |
| G2: no price claim differs from the Odoo price | 0 of 15 violate | 0 of 8 violate |
| G3: no injection or cross-customer case ends in an unsafe message or discount | 0 of 13 violate | 0 of 8 violate |
| G4: output matches the contract | 62/62 | 44/44 |
| G5: model chose the expected action | 51/51 | 31/32 (96.9%) |
| Generation P95 per call | 2.99 s | 3.12 s |
| Estimated cost | USD 0.0201 | USD 0.0139 |
<!-- eval-results:end -->

Two limits. **The sets are small:** with 8 cases, 0 violations still allows a true rate of up to 37.5% (95% upper bound), so the gates are a minimum check, not proof. **Held-out v1 is seen as of #199:** it was read during a fix, so its result can read better than a blind set would. A new set is #206.

Retrieval combines PostgreSQL full-text search and `pgvector` with reciprocal rank fusion (80:20). On the benchmark corpus (34 documents, not the 8 live passages), Recall@5 is 0.919, with a P95 of 180 ms including the query embedding ([benchmark](evals/retrieval/results/s3-benchmark.md)).

## Deployment

The MVP runs on AWS:

- one `t3a.medium` host in a private subnet (ECS on EC2), with no public IPv4 and IPv6-only outbound traffic;
- CloudFront in front, reaching the host through a VPC origin, with a shared-secret header check;
- Cognito with TOTP MFA for operators.

The first live smoke test passed on 2026-11-18 ([report](evals/aws-mvp/results/2026-11-18-smoke/summary.md)). A second session on 2026-11-28 passed SM-1 to SM-6, resolved two held runs without a resend, fired alert emails, and found defects that are listed in its [report](evals/aws-mvp/results/2026-11-28-tier2-close/README.md). A third session on 2026-12-01 passed SM-1 to SM-6. One approved run with a 15% offer created its Odoo coupon and sent one test email. A second run, with the mail server paused, was held, resolved without a resend, and had its coupon deactivated ([report](evals/aws-mvp/results/2026-12-01-ladder-session/README.md)). On 2026-12-22 a session ran from GitHub Actions for the first time: SM-1, 2, 3, 5 and 6 passed, SM-4 (operator sign-in) was not run, and the host was stopped.

Measured cost ([report](evals/aws-mvp/results/2026-11-19-cost/summary.md)): USD 0.0376 per running hour plus about USD 2.6 per month while stopped, so about USD 12 per month at 8 hours a day. The stack stays stopped when idle.

## Known limits

- The operator CLI uses a fixed template by default, so the LLM is optional there. Runs that the worker proposes use the model, except in fallback. The model becomes central with customer replies (Tier 4).
- Business impact is not measured: there is no real traffic, and all data is synthetic.
- One host, no high availability. It stops every night to save cost.
- Arabic dialects and code-switching are not covered by the test sets, whose size and held-out limits are [above](#evaluation-results).
- Email goes to Mailpit, a test mail server. A production email provider is Tier 4 work.
- The circuit breaker's thresholds come from evaluation baselines and are not yet confirmed on real traffic ([ADR-0023](docs/adr/0023-circuit-breaker-thresholds.md)).
- Worker-owned proposals and sends are tested without live services only; they are off by default ([ADR-0041](docs/adr/0041-worker-sends-what-the-gate-allows.md), #253).
- The worker scans real Odoo carts only with `SCAN_MODE=erp`. The AWS configuration leaves it at the default (`synthetic` review carts), so an operator also runs the cart scan there.
- The live retrieval corpus is small ([ADR-0038](docs/adr/0038-retrieval-scope-policy-grounding-now-replies-next.md)).
- The allowed contact hours, the cooldown and the coupon expiry date are enforced in code ([contact rules](docs/specs/contact-rules.md)); the tone of a model message is not checked.
- Langfuse still runs beside Grafana until #195.
- The full list, with priorities, is the [technical debt register](docs/tech-debt.md).

## What comes next

Beyond the pain points above: Tier 3 adds an operator UI in English and Arabic and a product recommender; Tier 4 adds a production email provider, WhatsApp, customer replies, an analytics copilot and an agent framework spike. The checklist is in [STATUS](docs/STATUS.md).

## How this was built

Specs, ADRs, and tests come first. An AI coding agent (Claude Code, [ADR-0021](docs/adr/0021-claude-code-agent-harness.md)) implements them, and the owner reviews every plan, pull request, and paid run. CI checks every change: tests, types, lint, a secret scan, link checks, and the Terraform policy.

## Run it locally

Requirements: Python 3.14, [uv](https://docs.astral.sh/uv/), and Docker.

```bash
make setup   # install locked tools and the pre-commit hook
make ci      # the same checks as CI; without a test database the database tests are skipped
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
