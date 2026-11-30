# Architecture overview

The diagrams follow the C4 levels, drawn as Mermaid flowcharts ([ADR-0011](../adr/0011-flowchart-diagrams-in-mermaid.md)), and show what is built today. The rules are in the `architecture-diagrams` skill. The steps of one run, in order, are in the [README run flow](../../README.md#run-flow-one-cart).

Each diagram has its own key. External systems are outside the engine, even when they run on the same host. Arrows point from the caller to the callee.

## C1: System context of the AI Retention Engine

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 18, "rankSpacing": 28, "padding": 8, "diagramPadding": 4}}}%%
flowchart TB
    subgraph main["System context: AI Retention Engine"]
        direction LR
        op(["<b>Marketing operator</b><br/>[Person]<br/>starts runs, approves offers"])
        customer(["<b>Customer</b><br/>[Person]<br/>left a cart behind"])
        engine["<b>AI Retention Engine</b><br/>[Software system]<br/>proposes and sends<br/>gated cart reminders"]
        odoo["<b>Odoo 19</b><br/>[External system]<br/>shop and system of record"]
        llm["<b>OpenAI</b><br/>[External system]<br/>drafts the message"]
        tg["<b>Telegram</b><br/>[External system]<br/>chat channel"]
        mail["<b>Mailpit</b><br/>[External system]<br/>test email channel"]
        idp["<b>Amazon Cognito</b><br/>[External system]<br/>operator sign-in"]
        obs["<b>Grafana Cloud</b><br/>[External system]<br/>observability"]

        op -- "starts and approves runs" --> engine
        op -- "signs in" --> idp
        engine -- "reads carts, creates coupons" --> odoo
        engine -- "asks for a draft<br/>(tokenized data)" --> llm
        engine -- "sends messages" --> tg
        engine -- "sends test emails" --> mail
        engine -- "verifies tokens" --> idp
        engine -- "exports metadata" --> obs
        tg -- "delivers the message" --> customer
        customer -- "shops and abandons a cart" --> odoo
    end
    subgraph legend["Key"]
        direction LR
        k_person(["Person"]) ~~~ k_system["Engine"] ~~~ k_external["External system"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef data fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef external fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef safety fill:#fee2e2,stroke:#b91c1c,color:#0f172a
    classDef infra fill:#ede9fe,stroke:#6d28d9,color:#0f172a
    class op,customer person
    class engine system
    class odoo,llm,tg,mail,idp,obs external
    classDef boundary fill:transparent,stroke:#94a3b8
    class k_person person
    class k_system system
    class k_external external
    class main,legend boundary
```

In the MVP an operator starts each proposal and each send. C1 shows Grafana Cloud only; Langfuse still receives telemetry until #195 removes it (see [deployment](#deployment-aws-mvp)). Only tokenized data goes to the model, and only metadata goes to telemetry, except tokenized text of synthetic evaluation runs.

## C2: Containers of the AI Retention Engine

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 18, "rankSpacing": 28, "padding": 8, "diagramPadding": 4}}}%%
flowchart TB
    subgraph main["Containers: AI Retention Engine"]
        direction LR
        op(["<b>Marketing operator</b><br/>[Person]"])
        subgraph engine["AI Retention Engine [Software system]"]
            api["<b>Approval API</b><br/>[Container: FastAPI]<br/>records decisions"]
            db[("<b>Engine database</b><br/>[Container: PostgreSQL, pgvector]<br/>runs, audit, budget,<br/>policy index")]
            cli["<b>Operator CLI</b><br/>[Container: Python]<br/>proposes and<br/>executes one run"]
            worker["<b>Worker</b><br/>[Container: Python]<br/>scans, expires,<br/>reconciles"]
        end
        llm["<b>OpenAI</b><br/>[External system]"]
        tg["<b>Telegram</b><br/>[External system]"]
        mail["<b>Mailpit</b><br/>[External system]"]
        odoo["<b>Odoo 19</b><br/>[External system]<br/>shop and its database"]

        op -- "approves [HTTPS]" --> api
        op -- "runs a command [SSM]" --> cli
        api -- "stores decisions [SQL]" --> db
        cli -- "stores proposals [SQL]" --> db
        worker -- "creates runs [SQL]" --> db
        db ~~~ llm
        cli -- "requests drafts [HTTPS]" ----> llm
        cli -- "sends chats [HTTPS]" ----> tg
        cli -- "sends email [SMTP]" ----> mail
        cli -- "reads carts, adds coupons<br/>[SQL, JSON-2]" ----> odoo
        worker -- "searches mail [HTTP]" ----> mail
        worker -- "scans carts, ends orphans<br/>[SQL, JSON-2]" ----> odoo
    end
    subgraph legend["Key"]
        direction LR
        k_person(["Person"]) ~~~ k_system["Engine"] ~~~ k_data[("Data store")] ~~~ k_external["External system"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef data fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef external fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef safety fill:#fee2e2,stroke:#b91c1c,color:#0f172a
    classDef infra fill:#ede9fe,stroke:#6d28d9,color:#0f172a
    class op person
    class api,cli,worker system
    class db data
    class llm,tg,mail,odoo external
    classDef boundary fill:transparent,stroke:#94a3b8
    class k_person person
    class k_system system
    class k_data data
    class k_external external
    class engine,main,legend boundary
```

| Arrow | Detail |
| :-- | :-- |
| CLI to engine database | Searches policies; stores proposals, claims and effects. |
| Worker to engine database | Creates runs, expires approvals, sets the fallback state, stores resolutions. |
| CLI to Odoo | Reads carts (SQL, read-only role); creates coupons (JSON-2). |
| Worker to Odoo | Scans carts (SQL, read-only role); checks coupons and deactivates proven orphans (JSON-2). |
| Worker to Mailpit | Searches mail evidence by Message-ID. The worker does not call Telegram. |

A C4 container is a running application or a data store, not a Docker container. The API, CLI and worker use one code base and one image. The API never reaches Odoo, the channels or the model (BND-1). Telemetry is left out here to keep the diagram readable: all three applications export to Grafana Cloud and, until #195, Langfuse ([deployment](#deployment-aws-mvp)).

## C3: Components of the operator CLI, proposal

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 18, "rankSpacing": 28, "padding": 8, "diagramPadding": 4}}}%%
flowchart TB
    subgraph main["Components: operator CLI, proposal"]
        direction LR
        op(["<b>Marketing operator</b><br/>[Person]"])
        subgraph cli["Operator CLI [Container: Python], model mode"]
            entry["<b>erp_cli</b><br/>[Component]<br/>checks settings, starts the step"]
            prop["<b>proposal</b><br/>[Component]<br/>runs the steps, checks the output"]
            tok["<b>privacy</b><br/>[Component]<br/>masks customer data"]
            ret["<b>retrieval (RAG)</b><br/>[Component: E5, FTS + pgvector]<br/>finds policy passages"]
            bud["<b>proposal_budget</b><br/>[Component]<br/>reserves and settles cost"]
            prov["<b>proposal_provider</b><br/>[Component: Responses API]<br/>LLM adapter, no tools"]
            gate["<b>policy</b><br/>[Component]<br/>ladder and safety gate"]
        end
        db[("<b>Engine database</b><br/>[Container: PostgreSQL]")]
        llm["<b>OpenAI</b><br/>[External system]"]

        op -- "propose --mode model" --> entry
        entry -- "starts one proposal" --> prop
        prop -- "1: masks request and cart" --> tok
        prop -- "2: asks for the ladder offer" --> gate
        prop -- "3: searches policies" --> ret
        prop -- "4: reserves worst-case cost" --> bud
        prop -- "5: asks for a draft" --> prov
        prop -- "6: evaluates the proposal" --> gate
        prop -- "stores the run and proposal [SQL]" --> db
        ret -- "queries passages [SQL]" --> db
        bud -- "locks the budget [SQL]" --> db
        prov -- "sends the masked payload [HTTPS]" --> llm
    end
    subgraph legend["Key"]
        direction LR
        k_person(["Person"]) ~~~ k_system["Engine"] ~~~ k_data[("Data store")] ~~~ k_external["External system"] ~~~ k_safety["Safety check"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef data fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef external fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef safety fill:#fee2e2,stroke:#b91c1c,color:#0f172a
    classDef infra fill:#ede9fe,stroke:#6d28d9,color:#0f172a
    class op person
    class entry,prop,ret,prov system
    class tok,bud,gate safety
    class db data
    class llm external
    classDef boundary fill:transparent,stroke:#94a3b8
    class k_person person
    class k_system system
    class k_data data
    class k_external external
    class k_safety safety
    class cli,main,legend boundary
```

The default `--mode fixed` skips retrieval, the budget and the model: `erp_cli` builds a fixed message with the ladder's offer and calls the same gate. The fallback state does the same inside `proposal`. The numbers are the order of the calls. Not drawn: `proposal` first reads the cart from Odoo through `odoo` (SQL, read-only).

## C3: Components of the operator CLI, execution

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 18, "rankSpacing": 28, "padding": 8, "diagramPadding": 4}}}%%
flowchart TB
    subgraph main["Components: operator CLI, execution"]
        direction LR
        op(["<b>Marketing operator</b><br/>[Person]"])
        subgraph cli["Operator CLI [Container: Python]"]
            entry["<b>erp_cli</b><br/>[Component]<br/>checks the exact confirmation"]
            exe["<b>execution</b><br/>[Component]<br/>claim, recheck, effects"]
            gate["<b>policy + gate_ledger</b><br/>[Component]<br/>gate recheck, daily budget"]
            priv["<b>privacy</b><br/>[Component]<br/>consent, allowlist, unmasking"]
            oc["<b>odoo</b><br/>[Component: JSON-2, SQL]<br/>cart read, coupon write"]
            chan["<b>channels</b><br/>[Component]<br/>message adapters"]
        end
        db[("<b>Engine database</b><br/>[Container: PostgreSQL]")]
        odoo["<b>Odoo 19</b><br/>[External system]"]
        tg["<b>Telegram</b><br/>[External system]"]
        mail["<b>Mailpit</b><br/>[External system]"]

        op -- "execute + run ID<br/>+ destination hash" --> entry
        entry -- "starts one execution" --> exe
        exe -- "1: rechecks the cart<br/>5: creates the coupon" --> oc
        exe -- "2: checks the recipient" --> priv
        exe -- "3: rechecks the gate" --> gate
        exe -- "4: claims the run [SQL]" --> db
        exe -- "6: sends once" --> chan
        gate -- "reserves the discount [SQL]" --> db
        oc -- "reads and writes<br/>[SQL read-only, JSON-2]" --> odoo
        chan -- "delivers [HTTPS]" --> tg
        chan -- "delivers [SMTP]" --> mail
    end
    subgraph legend["Key"]
        direction LR
        k_person(["Person"]) ~~~ k_system["Engine"] ~~~ k_data[("Data store")] ~~~ k_external["External system"] ~~~ k_safety["Safety check"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef data fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef external fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef safety fill:#fee2e2,stroke:#b91c1c,color:#0f172a
    classDef infra fill:#ede9fe,stroke:#6d28d9,color:#0f172a
    class op person
    class entry,exe,oc,chan system
    class gate,priv safety
    class db data
    class odoo,tg,mail external
    classDef boundary fill:transparent,stroke:#94a3b8
    class k_person person
    class k_system system
    class k_data data
    class k_external external
    class k_safety safety
    class cli,main,legend boundary
```

The gate, the cart and the recipient are checked again before each effect. Every effect is recorded before and after it runs, and an uncertain one is held for reconciliation, never resent ([ADR-0030](../adr/0030-execution-reconciliation-without-resend.md)).

## C3: Components of the worker

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 18, "rankSpacing": 28, "padding": 8, "diagramPadding": 4}}}%%
flowchart TB
    subgraph main["Components: worker"]
        direction TB
        subgraph w["Worker [Container: Python]"]
            loop["<b>full_stack_worker</b><br/>[Component]<br/>scheduled loop"]
            scan["<b>ErpCartScanner, SyntheticCartScanner</b><br/>[Components]<br/>eligibility and run creation"]
            br["<b>breaker</b><br/>[Component]<br/>may switch to fallback"]
            rec["<b>reconcile_stage</b><br/>[Component]<br/>resolves held effects"]
        end
        db[("<b>Engine database</b><br/>[Container: PostgreSQL]")]
        odb[("<b>Odoo database</b><br/>[PostgreSQL]")]
        odoo["<b>Odoo 19</b><br/>[External system]"]
        mail["<b>Mailpit</b><br/>[External system]"]

        loop -- "scans one page" --> scan
        loop -- "checks failures" --> br
        loop -- "every few minutes" --> rec
        loop -- "expires approvals [SQL]" --> db
        scan -- "reads carts [SQL, read-only]" --> odb
        scan -- "creates runs [SQL]" --> db
        br -- "sets the runtime state [SQL]" --> db
        rec -- "stores resolutions [SQL]" --> db
        rec -- "checks coupons, deactivates<br/>orphans [JSON-2]" --> odoo
        rec -- "searches by Message-ID [HTTP]" --> mail
    end
    subgraph legend["Key"]
        direction LR
        k_system["Engine"] ~~~ k_data[("Data store")] ~~~ k_external["External system"] ~~~ k_safety["Safety check"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef data fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef external fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef safety fill:#fee2e2,stroke:#b91c1c,color:#0f172a
    classDef infra fill:#ede9fe,stroke:#6d28d9,color:#0f172a
    class loop,scan,rec system
    class br safety
    class db data
    class odb,odoo,mail external
    classDef boundary fill:transparent,stroke:#94a3b8
    class k_system system
    class k_data data
    class k_external external
    class k_safety safety
    class w,main,legend boundary
```

The worker never proposes or sends today (TD-8, [ADR-0039](../adr/0039-operator-started-execution-in-the-mvp.md)).

## Deployment: AWS MVP

The MVP runs on one ECS-on-EC2 host in a private subnet ([ADR-0019](../adr/0019-aws-ecs-on-ec2-cloud-runtime.md), [ADR-0020](../adr/0020-aws-cloudfront-s3-edge-and-backups.md), [ADR-0024](../adr/0024-mvp-ecs-task-layout-and-cloudfront-origin.md), [ADR-0027](../adr/0027-operator-container-in-core-task.md)). All containers are in one ECS task in bridge mode, so they reach each other by link name. Ports and auth per hop are in [data-connections.md](data-connections.md#aws-mvp-network).

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 18, "rankSpacing": 28, "padding": 8, "diagramPadding": 4}}}%%
flowchart TB
    subgraph main["Deployment: AWS MVP"]
        direction LR
        person(["<b>Operator</b><br/>[Person]"])
        cognito["<b>Cognito</b><br/>[Infrastructure]<br/>sign-in, TOTP MFA"]
        cf["<b>CloudFront</b><br/>[Infrastructure]<br/>HTTPS edge"]
        ssm["<b>SSM Run Command</b><br/>[Infrastructure]"]
        ui[("<b>S3 UI bucket</b><br/>[Infrastructure]<br/>for the Tier 3 UI")]
        subgraph host["EC2 t3a.medium, private subnet, no public IPv4 [Deployment node], one ECS task"]
            api["<b>approval-api</b><br/>[Container instance]"]
            op["<b>operator</b><br/>[Container instance]<br/>runs the CLI"]
            worker["<b>worker</b><br/>[Container instance]"]
            alloy["<b>alloy</b><br/>[Infrastructure]<br/>host and database metrics"]
            subgraph svc["Local services, reached by link name"]
                db[("<b>engine-db</b><br/>[PostgreSQL]")]
                odoo["<b>odoo, odoo-db</b><br/>[External system]"]
                mail["<b>mailpit</b><br/>[External system]"]
            end
        end
        llm["<b>OpenAI</b><br/>[External system]"]
        tg["<b>Telegram</b><br/>[External system]"]
        graf["<b>Grafana Cloud</b><br/>[External system]"]

        person -- "signs in [PKCE]" --> cognito
        person -- "calls [HTTPS, token]" --> cf
        person -- "runs commands [IAM]" --> ssm
        cf -- "/* [OAC]" --> ui
        cf -- "/api/* [VPC origin]" --> api
        ssm -- "docker exec" --> op
        api -- "engine-db [SQL]" --> svc
        op -- "uses all [SQL,<br/>JSON-2, SMTP]" ---> svc
        worker -- "uses all [SQL, JSON-2, HTTP]" --> svc
        alloy -- "reads both databases [SQL]" --> svc
        op -- "requests drafts [HTTPS]" ---> llm
        op -- "sends chats [HTTPS]" ---> tg
        alloy -- "sends [OTLP]" --> graf
    end
    subgraph legend["Key"]
        direction LR
        k_person(["Person"]) ~~~ k_system["Engine"] ~~~ k_data[("Data store")] ~~~ k_external["External system"] ~~~ k_infra["Infrastructure"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef data fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef external fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef safety fill:#fee2e2,stroke:#b91c1c,color:#0f172a
    classDef infra fill:#ede9fe,stroke:#6d28d9,color:#0f172a
    class person person
    class api,op,worker system
    class db,ui data
    class odoo,mail,llm,tg,graf external
    class cognito,ssm,cf,alloy infra
    classDef boundary fill:transparent,stroke:#94a3b8
    class k_person person
    class k_system system
    class k_data data
    class k_external external
    class k_infra infra
    class host,svc,main,legend boundary
```

Not drawn: the one-shot `initialize` and `model-sync` containers; the `approval-api` read of the Cognito public keys (HTTPS); and `worker`, `approval-api` and `operator` export OTLP to Grafana Cloud directly and to Langfuse through the CloudFront relay (Langfuse is IPv4-only, `F-078`). The only inbound path is CloudFront to the API port. There is no NAT, no Elastic IP, and port 22 is closed. The live smoke checks this ([2026-11-18 report](../../evals/aws-mvp/results/2026-11-18-smoke/summary.md)).

## Target view: Tier 4 (planned, not built)

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 18, "rankSpacing": 28, "padding": 8, "diagramPadding": 4}}}%%
flowchart TB
    subgraph main["Target view: Tier 4 (planned, not built)"]
        direction LR
        customer(["<b>Customer</b><br/>[Person]"])
        op(["<b>Marketing operator</b><br/>[Person]"])
        subgraph t4["Tier 4 slices (planned)"]
            reply["<b>Inbound replies</b><br/>sessions, product and policy RAG,<br/>human handover"]
            camp["<b>Campaign builder</b><br/>slow products to segments"]
            copilot["<b>Analytics copilot</b><br/>questions over read-only data"]
        end
        core["<b>Today's engine</b><br/>gate, approval, execution"]
        data[("<b>Read-only Odoo data</b>")]

        customer -- "answers a reminder" --> reply
        op -- "approves campaigns" --> camp
        op -- "asks questions" --> copilot
        reply -- "proposes through the gate" --> core
        camp -- "proposes through the gate" --> core
        reply -- "reads products" --> data
        camp -- "reads sales" --> data
        copilot -- "guarded queries" --> data
    end
    subgraph legend["Key"]
        direction LR
        k_person(["Person"]) ~~~ k_system["Built today"] ~~~ k_data[("Read-only data")] ~~~ k_infra["Planned"]
    end
    main ~~~ legend

    classDef person fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef system fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef data fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef external fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef safety fill:#fee2e2,stroke:#b91c1c,color:#0f172a
    classDef infra fill:#ede9fe,stroke:#6d28d9,color:#0f172a
    class customer,op person
    class core system
    class reply,camp,copilot infra
    class data data
    classDef boundary fill:transparent,stroke:#94a3b8
    class k_person person
    class k_system system
    class k_data data
    class k_infra infra
    class t4,main,legend boundary
```

Post-MVP, see the [STATUS roadmap](../STATUS.md). Purple = planned. Whatever plans an action, money and side effects stay behind the same gate, approval and execution code.

## Architecture constraints

- Odoo remains the system of record. The engine reads its database and uses the Odoo API for state changes; AI-owned state is stored separately ([ADR-0001](../adr/0001-odoo-system-of-record-and-ai-database.md)).
- The API, the worker and the operator CLI are entrypoints in one modular monolith ([ADR-0002](../adr/0002-modular-monolith.md)). In the MVP an operator starts each proposal and execution ([ADR-0039](../adr/0039-operator-started-execution-in-the-mvp.md)); worker-owned execution ([ADR-0012](../adr/0012-worker-owned-agent-execution.md)) is the target (TD-8). Scheduled jobs are used instead of a streaming platform ([ADR-0004](../adr/0004-batch-over-streaming.md)).
- The retrieval store is PostgreSQL full-text search plus `pgvector` ([ADR-0015](../adr/0015-postgresql-retrieval-store.md)); its scope is [ADR-0038](../adr/0038-retrieval-scope-policy-grounding-now-replies-next.md).
- The model is `gpt-6-luna`, chosen for the POC ([ADR-0016](../adr/0016-s2-llm-evaluation-and-model-selection.md)), behind a provider-neutral port ([ADR-0003](../adr/0003-llm-interface-and-model-selection.md)). Only synthetic data may be sent to cloud services; the telemetry data rule is in [ADR-0029](../adr/0029-observability-topology-and-telemetry-data-rule.md).
- Module boundaries are checked in CI (`scripts/check_import_boundaries.py`, [ADR-0028](../adr/0028-explicit-run-state-machine-instead-of-langgraph.md)).
