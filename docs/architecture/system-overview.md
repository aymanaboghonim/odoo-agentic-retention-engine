# Architecture overview

The diagrams follow the C4 levels, drawn as Mermaid flowcharts ([ADR-0011](../adr/0011-flowchart-diagrams-in-mermaid.md)), and show what is built today. The rules are in the `architecture-diagrams` skill. The steps of one run, in order, are in the [README run flow](../../README.md#run-flow-one-cart).

Each diagram has its own key. External systems are outside the engine, even when they run on the same host. Larger levels are split by purpose, so each part can be read at a glance.

## C1: System context of the AI Retention Engine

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
    subgraph main["System context: AI Retention Engine"]
        direction LR
        op(["<b>Marketing operator</b><br/>[Person]<br/>starts and approves runs"])
        cust(["<b>Customer</b><br/>[Person]<br/>left a cart behind"])
        eng["<b>AI Retention Engine</b><br/>[Software system]<br/>proposes and sends<br/>gated cart reminders"]
        idp["<b>Amazon Cognito</b><br/>[External system]<br/>operator sign-in"]
        llm["<b>LLM provider</b><br/>[External system]<br/>Anthropic or OpenAI<br/>drafts the message"]
        obs["<b>Grafana Cloud</b><br/>[External system]<br/>observability"]
        mail["<b>Mailpit</b><br/>[External system]<br/>receives test email"]
        tg["<b>Telegram</b><br/>[External system]<br/>delivers to the customer"]
        odoo["<b>Odoo 19</b><br/>[External system]<br/>shop, system of record"]
        op -- "starts, approves" --> eng
        eng -- "verifies sign-in" --> idp
        eng -- "asks for a draft" --> llm
        eng -- "sends metadata" --> obs
        eng -- "sends test email" --> mail
        eng -- "sends messages" --> tg
        eng -- "reads carts,<br/>creates coupons" --> odoo
        cust -- "shops, abandons a cart" --> odoo
    end
    subgraph legend["Key"]
        direction LR
        k0(["Person"]) ~~~ k1["Engine"] ~~~ k2["External system"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef external fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef boundary fill:transparent,stroke:#94a3b8
    class op,cust,k0 person
    class eng,k1 system
    class idp,llm,obs,mail,tg,odoo,k2 external
    class main,legend boundary
```

An operator starts each proposal and each send, unless `WORKER_RUNS` gives them to the worker ([ADR-0041](../adr/0041-worker-sends-what-the-gate-allows.md)); the diagrams show the operator path. Approvers sign in through Cognito. C1 shows Grafana Cloud only; Langfuse still receives telemetry until #195 removes it (see [deployment](#deployment-aws-mvp)). Only tokenized data goes to the model, and only metadata goes to telemetry, except tokenized text of synthetic evaluation runs.

## C2: Containers of the AI Retention Engine

A C4 container is a running application or a data store, not a Docker container. The engine has four: the operator CLI, the approval API, the worker, and the engine database. The first three use one code base and one image.

### C2, part 1: propose and send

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
    subgraph main["Containers: propose and send"]
        direction LR
        op(["<b>Marketing operator</b><br/>[Person]"])
        cli["<b>Operator CLI</b><br/>[Container: Python]<br/>proposes and executes one run"]
        db[("<b>Engine database</b><br/>[Container: PostgreSQL, pgvector]<br/>runs, audit, budget, policies")]
        llm["<b>LLM provider</b><br/>[External system]<br/>Anthropic or OpenAI"]
        odoo["<b>Odoo 19</b><br/>[External system]<br/>shop and its database"]
        tg["<b>Telegram</b><br/>[External system]"]
        mail["<b>Mailpit</b><br/>[External system]"]
        op -- "runs commands [SSM]" --> cli
        cli -- "stores proposals, effects [SQL]" --> db
        cli -- "requests drafts [HTTPS]" --> llm
        cli -- "reads carts [SQL],<br/>creates coupons [JSON-2]" --> odoo
        cli -- "sends chats [HTTPS]" --> tg
        cli -- "sends email [SMTP]" --> mail
    end
    subgraph legend["Key"]
        direction LR
        k0(["Person"]) ~~~ k1["Engine"] ~~~ k2["Data store"] ~~~ k3["External system"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef data fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef external fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef boundary fill:transparent,stroke:#94a3b8
    class op,k0 person
    class cli,k1 system
    class db,k2 data
    class llm,odoo,tg,mail,k3 external
    class main,legend boundary
```

### C2, part 2: decide and maintain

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
    subgraph main["Containers: decide and maintain"]
        direction LR
        op(["<b>Marketing operator</b><br/>[Person]"])
        api["<b>Approval API</b><br/>[Container: FastAPI]<br/>records decisions"]
        worker["<b>Worker</b><br/>[Container: Python]<br/>scans, expires, reconciles"]
        db[("<b>Engine database</b><br/>[Container: PostgreSQL, pgvector]<br/>runs, audit, budget, policies")]
        odoo["<b>Odoo 19</b><br/>[External system]<br/>shop and its database"]
        mail["<b>Mailpit</b><br/>[External system]"]
        op -- "approves [HTTPS]" --> api
        api -- "stores decisions [SQL]" --> db
        worker -- "creates and resolves runs [SQL]" --> db
        worker -- "scans carts [SQL],<br/>ends orphan coupons [JSON-2]" --> odoo
        worker -- "searches mail [HTTP]" --> mail
    end
    subgraph legend["Key"]
        direction LR
        k0(["Person"]) ~~~ k1["Engine"] ~~~ k2["Data store"] ~~~ k3["External system"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef data fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef external fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef boundary fill:transparent,stroke:#94a3b8
    class op,k0 person
    class api,worker,k1 system
    class db,k2 data
    class odoo,mail,k3 external
    class main,legend boundary
```

| Container | What it does with each neighbor |
| :-- | :-- |
| Operator CLI | Searches policies and stores proposals, claims and effects (engine database). Reads carts with a read-only role and creates coupons (Odoo). |
| Approval API | Records decisions. It never reaches Odoo, the channels or the model (BND-1). |
| Worker | Creates runs, expires approvals, sets the fallback state, stores resolutions. Scans carts with a read-only role, checks coupons, and deactivates proven orphans (Odoo). Searches mail evidence by Message-ID. It never calls Telegram. With `WORKER_RUNS=off` it does not call the model, create coupons or send; with `propose` it calls the model, and with `execute` it also creates coupons and sends email. |

All three applications export to Grafana Cloud and, until #195, Langfuse. Telemetry is left out of the C2 diagrams to keep them readable ([deployment](#deployment-aws-mvp)).

## C3: Components of the operator CLI, proposal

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
    subgraph main["Components: operator CLI, proposal (model mode)"]
        direction TB
        subgraph s0["Start"]
            direction LR
            op(["<b>Marketing operator</b><br/>[Person]<br/>propose --mode model"])
            cli["<b>erp_cli</b><br/>[Component]<br/>checks settings"]
            pr["<b>proposal</b><br/>[Component]<br/>runs the steps below"]
            op --> cli --> pr
        end
        subgraph s1["Prepare"]
            direction LR
            a["<b>1 privacy</b><br/>[Component]<br/>masks request and cart"]
            b["<b>2 policy</b><br/>[Component]<br/>ladder sets the offer"]
            c["<b>3 retrieval (RAG)</b><br/>[Component]<br/>finds policies, reads engine DB"]
            a --> b --> c
        end
        subgraph s2["Draft and check"]
            direction LR
            d["<b>4 proposal_budget</b><br/>[Component]<br/>reserves cost, engine DB"]
            e["<b>5 proposal_provider</b><br/>[Component]<br/>LLM adapter, calls the provider"]
            f["<b>6 policy</b><br/>[Component]<br/>safety gate"]
            d --> e --> f
        end
        s0 --> s1 --> s2
    end
    subgraph legend["Key"]
        direction LR
        k0(["Person"]) ~~~ k1["Engine"] ~~~ k2["Safety check"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef safety fill:#fee2e2,stroke:#b91c1c,color:#0f172a
    classDef boundary fill:transparent,stroke:#94a3b8
    class op,k0 person
    class cli,pr,c,e,k1 system
    class a,b,d,f,k2 safety
    class main,legend,s0,s1,s2 boundary
```

The numbers and arrows are the order of the calls that `proposal` makes; the boxes do not call each other. `proposal` first reads the cart from Odoo (SQL, read-only), and it stores the run and the proposal in the engine database. The default `--mode fixed` skips retrieval, the budget and the model: `erp_cli` builds a fixed message with the ladder's offer and calls the same gate. The fallback state does the same inside `proposal`.

## C3: Components of the operator CLI, execution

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
    subgraph main["Components: operator CLI, execution"]
        direction TB
        subgraph s0["Start"]
            direction LR
            op(["<b>Marketing operator</b><br/>[Person]<br/>execute, run ID, hash"])
            cli["<b>erp_cli</b><br/>[Component]<br/>checks the confirmation"]
            ex["<b>execution</b><br/>[Component]<br/>runs the steps below"]
            op --> cli --> ex
        end
        subgraph s1["Recheck"]
            direction LR
            a["<b>1 odoo</b><br/>[Component]<br/>rechecks the cart"]
            b["<b>2 privacy</b><br/>[Component]<br/>checks the recipient"]
            c["<b>3 policy, gate_ledger</b><br/>[Component]<br/>gate and budget"]
            a --> b --> c
        end
        subgraph s2["Act once"]
            direction LR
            d["<b>4 execution</b><br/>[Component]<br/>claims the run, engine DB"]
            e["<b>5 odoo</b><br/>[Component]<br/>creates the coupon, Odoo"]
            f["<b>6 channels</b><br/>[Component]<br/>Telegram or Mailpit"]
            d --> e --> f
        end
        s0 --> s1 --> s2
    end
    subgraph legend["Key"]
        direction LR
        k0(["Person"]) ~~~ k1["Engine"] ~~~ k2["Safety check"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef safety fill:#fee2e2,stroke:#b91c1c,color:#0f172a
    classDef boundary fill:transparent,stroke:#94a3b8
    class op,k0 person
    class cli,ex,a,d,e,f,k1 system
    class b,c,k2 safety
    class main,legend,s0,s1,s2 boundary
```

The arrows are the order of the calls that `execution` makes. The gate, the cart and the recipient are checked again before each effect. Every effect is recorded before and after it runs, and an uncertain one is held for reconciliation, never resent ([ADR-0030](../adr/0030-execution-reconciliation-without-resend.md)).

## C3: Components of the worker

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
    subgraph main["Components: worker"]
        direction LR
        loop["<b>full_stack_worker</b><br/>[Component]<br/>scheduled loop"]
        a["<b>db</b><br/>[Component]<br/>expires old approvals"]
        b["<b>breaker</b><br/>[Component]<br/>may switch to fallback"]
        c["<b>ErpCartScanner</b><br/>[Component]<br/>finds carts, creates runs"]
        d["<b>reconcile_stage</b><br/>[Component]<br/>resolves held effects"]
        edb[("<b>Engine database</b><br/>[Container: PostgreSQL]")]
        odb["<b>Odoo database</b><br/>[External, read-only]"]
        odoo["<b>Odoo 19, Mailpit</b><br/>[External systems]"]
        loop --> a & b & c & d
        a & b & c & d -- "[SQL]" --> edb
        c -- "reads carts [SQL]" --> odb
        d -- "checks evidence<br/>[JSON-2, HTTP]" --> odoo
    end
    subgraph legend["Key"]
        direction LR
        k0["Engine"] ~~~ k1["Data store"] ~~~ k2["External system"] ~~~ k3["Safety check"]
    end
    main ~~~ legend

    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef data fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef external fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef safety fill:#fee2e2,stroke:#b91c1c,color:#0f172a
    classDef boundary fill:transparent,stroke:#94a3b8
    class loop,a,c,d,k0 system
    class edb,k1 data
    class odb,odoo,k2 external
    class b,k3 safety
    class main,legend boundary
```

In synthetic mode `SyntheticCartScanner` takes the place of `ErpCartScanner`. `reconcile_stage` runs every `RECONCILE_INTERVAL_MINUTES`; it can also deactivate a proven orphan coupon in Odoo. With `WORKER_RUNS=propose` or `execute`, `worker_runs` also closes interrupted runs, sends and proposes in each pass, before the scan ([ADR-0041](../adr/0041-worker-sends-what-the-gate-allows.md), [spec](../specs/worker-execution.md)). The diagram shows `off`. In ERP mode the worker also ends waiting runs whose cart changed.

## Deployment: AWS MVP

The MVP runs on one ECS-on-EC2 host (`t3a.medium`) in a private subnet ([ADR-0019](../adr/0019-aws-ecs-on-ec2-cloud-runtime.md), [ADR-0020](../adr/0020-aws-cloudfront-s3-edge-and-backups.md), [ADR-0024](../adr/0024-mvp-ecs-task-layout-and-cloudfront-origin.md), [ADR-0027](../adr/0027-operator-container-in-core-task.md)). All containers are in one ECS task in bridge mode, so they reach each other by link name. Ports and auth per hop are in [data-connections.md](data-connections.md#aws-mvp-network).

### Deployment, part 1: request path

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
    subgraph main["Deployment, AWS MVP: request path"]
        direction LR
        op(["<b>Operator</b><br/>[Person]"])
        cog["<b>Cognito</b><br/>[Infrastructure]<br/>sign-in, TOTP MFA"]
        cf["<b>CloudFront</b><br/>[Infrastructure]<br/>HTTPS edge"]
        s3[("<b>S3 UI bucket</b><br/>[Infrastructure]<br/>for the Tier 3 UI")]
        subgraph host["EC2, private subnet, no public IPv4"]
            direction LR
            api["<b>approval-api</b><br/>[Container instance]"]
            db[("<b>engine-db</b><br/>[PostgreSQL]")]
            api -- "[SQL]" --> db
        end
        op -- "signs in [PKCE]" --> cog
        op -- "calls [HTTPS, token]" --> cf
        cf -- "/* [OAC]" --> s3
        cf -- "/api/* [VPC origin]" --> api
    end
    subgraph legend["Key"]
        direction LR
        k0(["Person"]) ~~~ k1["Engine"] ~~~ k2["Data store"] ~~~ k3["Infrastructure"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef data fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef infra fill:#ede9fe,stroke:#6d28d9,color:#0f172a
    classDef boundary fill:transparent,stroke:#94a3b8
    class op,k0 person
    class api,k1 system
    class s3,db,k2 data
    class cog,cf,k3 infra
    class main,legend,host boundary
```

### Deployment, part 2: operator and background path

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
    subgraph main["Deployment, AWS MVP: operator and background path"]
        direction LR
        op(["<b>Operator</b><br/>[Person]"])
        ssm["<b>SSM</b><br/>[Infrastructure]<br/>Run Command"]
        subgraph host["EC2, private subnet, no public IPv4"]
            direction LR
            cli["<b>operator</b><br/>[Container instance]<br/>runs the CLI"]
            wk["<b>worker</b><br/>[Container instance]"]
            al["<b>alloy</b><br/>[Infrastructure]<br/>metrics"]
            svc["<b>Local services</b><br/>[Containers]<br/>engine-db, odoo, odoo-db, mailpit"]
            cli & wk & al --> svc
        end
        llm["<b>LLM provider, Telegram</b><br/>[External systems]"]
        gr["<b>Grafana Cloud</b><br/>[External system]"]
        op -- "[IAM]" --> ssm
        ssm -- "docker exec" --> cli
        cli -- "[HTTPS]" --> llm
        al -- "[OTLP]" --> gr
    end
    subgraph legend["Key"]
        direction LR
        k0(["Person"]) ~~~ k1["Engine"] ~~~ k2["External system"] ~~~ k3["Infrastructure"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef external fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef infra fill:#ede9fe,stroke:#6d28d9,color:#0f172a
    classDef boundary fill:transparent,stroke:#94a3b8
    class op,k0 person
    class cli,wk,k1 system
    class svc,llm,gr,k2 external
    class ssm,al,k3 infra
    class main,legend,host boundary
```

| From | To local services |
| :-- | :-- |
| `operator` | engine-db and odoo-db (SQL), Odoo (JSON-2), Mailpit (SMTP, HTTP) |
| `worker` | engine-db and odoo-db (SQL), Odoo (JSON-2), Mailpit (HTTP) |
| `alloy` | engine-db and odoo-db (SQL, metrics only) |

Not drawn: the one-shot `initialize` and `model-sync` containers; the `approval-api` read of the Cognito public keys (HTTPS); and `worker`, `approval-api` and `operator` export OTLP to Grafana Cloud directly and to Langfuse through the CloudFront relay (Langfuse is IPv4-only, `F-078`). The only inbound path is CloudFront to the API port. There is no NAT, no Elastic IP, and port 22 is closed. The live smoke checks this ([2026-11-18 report](../../evals/aws-mvp/results/2026-11-18-smoke/summary.md)).

## Target view: Tier 4 (planned, not built)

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
    subgraph main["Target view: Tier 4 (planned, not built)"]
        direction LR
        cust(["<b>Customer</b><br/>[Person]"])
        op(["<b>Marketing operator</b><br/>[Person]"])
        r["<b>Inbound replies</b><br/>[Planned]<br/>product and policy RAG, handover"]
        c["<b>Campaign builder</b><br/>[Planned]<br/>slow products to segments"]
        a["<b>Analytics copilot</b><br/>[Planned]<br/>questions over read-only data"]
        core["<b>Today's engine</b><br/>[Built]<br/>gate, approval, execution"]
        data[("<b>Odoo data</b><br/>[Read-only]")]
        cust -- "answers" --> r
        op -- "approves" --> c
        op -- "asks" --> a
        r & c -- "proposes" --> core
        r & c & a -- "reads" --> data
    end
    subgraph legend["Key"]
        direction LR
        k0(["Person"]) ~~~ k1["Built today"] ~~~ k2["Data store"] ~~~ k3["Planned"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef data fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef infra fill:#ede9fe,stroke:#6d28d9,color:#0f172a
    classDef boundary fill:transparent,stroke:#94a3b8
    class cust,op,k0 person
    class core,k1 system
    class data,k2 data
    class r,c,a,k3 infra
    class main,legend boundary
```

After the MVP, see the [STATUS roadmap](../STATUS.md). Whatever plans an action, money and side effects stay behind the same gate, approval and execution code.

## Architecture constraints

- Odoo remains the system of record. The engine reads its database and uses the Odoo API for state changes; AI-owned state is stored separately ([ADR-0001](../adr/0001-odoo-system-of-record-and-ai-database.md)).
- The API, the worker and the operator CLI are entrypoints in one modular monolith ([ADR-0002](../adr/0002-modular-monolith.md)). The worker proposes and executes when `WORKER_RUNS` allows it ([ADR-0041](../adr/0041-worker-sends-what-the-gate-allows.md)); the CLI stays for supervised sends and as break-glass ([ADR-0039](../adr/0039-operator-started-execution-in-the-mvp.md)). Scheduled jobs are used instead of a streaming platform ([ADR-0004](../adr/0004-batch-over-streaming.md)).
- The retrieval store is PostgreSQL full-text search plus `pgvector` ([ADR-0015](../adr/0015-postgresql-retrieval-store.md)); its scope is [ADR-0038](../adr/0038-retrieval-scope-policy-grounding-now-replies-next.md).
- The default model is Claude Haiku 5.5 at `low` effort, with `gpt-6-luna` as the backup ([ADR-0044](../adr/0044-claude-haiku-is-the-default-model.md)), behind a provider-neutral port ([ADR-0003](../adr/0003-llm-interface-and-model-selection.md)). `LLM_PROFILE` picks between the released profiles ([ADR-0043](../adr/0043-llm-profiles-one-setting-picks-the-model.md)); the AWS configuration stays on Luna `low` until #280. Only synthetic data may be sent to cloud services; the telemetry data rule is in [ADR-0029](../adr/0029-observability-topology-and-telemetry-data-rule.md).
- Module boundaries are checked in CI (`scripts/check_import_boundaries.py`, [ADR-0028](../adr/0028-explicit-run-state-machine-instead-of-langgraph.md)).
