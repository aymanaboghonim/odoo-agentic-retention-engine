# Data connections and data channels

Issue: #26. This page lists only connections that accepted ADRs already decide. The AWS MVP network is in [AWS MVP network](#aws-mvp-network); what is still open is in [Not decided yet](#not-decided-yet). Do not read a missing value as a default.

## Connections

| From | To | Purpose | Access rule | Decided in |
| :-- | :-- | :-- | :-- | :-- |
| Engine | Odoo database | Read abandoned carts and customer history | Read-only database role. Never writes. | [ADR-0001](../adr/0001-odoo-system-of-record-and-ai-database.md) |
| Operator CLI, worker | Odoo API | Create a coupon (CLI, or the worker with `WORKER_RUNS=execute`); deactivate a proven orphan coupon (worker) | Only path that changes Odoo ([ADR-0041](../adr/0041-worker-sends-what-the-gate-allows.md)). Odoo applies business rules and taxes. | [ADR-0001](../adr/0001-odoo-system-of-record-and-ai-database.md), [ADR-0012](../adr/0012-worker-owned-agent-execution.md) |
| Engine | AI database | Runs, audit log, budgets, approvals, execution records, consents, policy passages (customer features: Tier 3) | Separate Postgres container with its own database and role | [ADR-0001](../adr/0001-odoo-system-of-record-and-ai-database.md) |
| Operator CLI, worker | Messaging channels | Sends approved messages. There is no inbound customer channel in the flow yet. | Through `ChannelPort` (Telegram first) and `EmailPort` (Mailpit in the POC). The operator CLI dispatches; the worker does too, by email only, with `WORKER_RUNS=execute` ([ADR-0041](../adr/0041-worker-sends-what-the-gate-allows.md)). Local S4 transports are in [ADR-0017](../adr/0017-s4-local-channel-transport.md). | [ADR-0013](../adr/0013-poc-channels-and-whatsapp-verification.md), [ADR-0012](../adr/0012-worker-owned-agent-execution.md), [ADR-0017](../adr/0017-s4-local-channel-transport.md) |
| Engine | LLM provider | Model calls | Through one `LLMClient` port. Only synthetic data is sent to cloud; PII is masked first. | [ADR-0003](../adr/0003-llm-interface-and-model-selection.md) |
| Operator CLI, worker | Retrieval store | Search policy text (products: Tier 4) | Through a `Retriever` port. The store is a derived index, never the source of truth. | [ADR-0006](../adr/0006-retrieval-store-benchmark.md) |
| Engine | Observability services | Traces, metrics, logs, LLM traces | Metadata only from an attribute allowlist; no customer identifier or text ([spec](../specs/observability-telemetry.md)). Grafana Cloud over IPv6; Langfuse Cloud through a CloudFront relay from the AWS host (Langfuse has no AAAA, F-078) | [ADR-0029](../adr/0029-observability-topology-and-telemetry-data-rule.md) |

### Local POC channel transports

- Telegram uses the HTTPS Bot API. Local inbound updates use `getUpdates`
  polling; the adapter rejects a configured webhook rather than changing it.
  The bot token is embedded in the API URL and must not appear in logs or
  errors. Normalized inbound events are handed to the API ingress boundary.
  The S4 test message goes through the worker dispatcher; ERP Telegram
  messages go through the operator CLI only; the worker sends email only ([ADR-0041](../adr/0041-worker-sends-what-the-gate-allows.md)). See
  [F-039](../facts-register.md#f-039) and [ADR-0017](../adr/0017-s4-local-channel-transport.md).
- Local email uses SMTP to Mailpit at `127.0.0.1:1025`; the Mailpit UI/API is
  `http://127.0.0.1:8025`. Mailpit's defaults do not use SMTP encryption,
  SMTP authentication, or UI/API authentication. Both ports are bound to
  loopback and carry synthetic test data only. The pinned image and API
  contract are recorded in [F-040](../facts-register.md#f-040).
- These values and transports apply only to local POC verification. Production
  transport, authentication, and network topology remain undecided.

## AWS MVP network

Decided in [ADR-0024](../adr/0024-mvp-ecs-task-layout-and-cloudfront-origin.md) and [ADR-0027](../adr/0027-operator-container-in-core-task.md); checked live by the smoke (SM-1..SM-6, [spec](../specs/aws-mvp-deployment.md)).

| From | To | Protocol and port | Auth |
| :-- | :-- | :-- | :-- |
| Browser or CLI | CloudFront | HTTPS 443 (HTTP redirects) | Cognito access token (bearer) on `/api/*` |
| CloudFront | S3 UI bucket | HTTPS | Origin access control (OAC); the bucket blocks public access |
| CloudFront | approval-api | HTTP 8080 through a VPC origin into the private subnet | Security group allows only the CloudFront prefix list; the API also requires `X-Origin-Verify` (403 without it) |
| approval-api | Cognito JWKS | HTTPS (IPv6) | Public keys; the API checks signature, issuer, `client_id`, and `cognito:groups` |
| worker, approval-api, operator | engine-db | PostgreSQL 5432 on the task's bridge network | Engine role (password from SSM) |
| worker, operator | odoo-db | PostgreSQL 5432 on the bridge network | `odoo_ro`, read-only (SM-5) |
| worker, operator | Odoo | HTTP 8069 on the bridge network, JSON-2 | Named Odoo API key (SSM) |
| operator (send), worker and operator (evidence) | Mailpit | SMTP 1025 and HTTP 8025 on the bridge network | None (synthetic mail only, not published on the host) |
| operator | LLM provider, Telegram | HTTPS over IPv6 (egress-only internet gateway; no IPv4 internet path) | API key, bot token (SSM) |
| worker, approval-api, operator, alloy | Grafana Cloud | HTTPS over IPv6 | Write token (SSM) |
| worker, approval-api, operator | Langfuse through a CloudFront relay | HTTPS | Relay key and Langfuse keys (SSM) |
| alloy | engine-db, odoo-db | PostgreSQL 5432 on the bridge network | `aorte_monitor` (LOGIN and CONNECT only) |
| model-sync | S3 backups bucket | HTTPS (dual-stack) | Task role, read-only |
| Owner | Odoo UI, Mailpit UI | SSM port forwarding to host ports 18069, 18025 | IAM (SSO); no security group rule |

## Three data channels

Each channel has one job. Mixing them is a design error.

### 1. Read-only SQL

- Reads Odoo data for the abandoned-cart scan. Customer features (RFM, CLV, churn) are Tier 3.
- Uses the read-only database role. It cannot change Odoo data.
- The worker runs the scan on a schedule ([ADR-0004](../adr/0004-batch-over-streaming.md)).

### 2. Odoo API

- Used only when the engine must change state: create a coupon, or deactivate an orphan one. Campaigns are Tier 4.
- Odoo keeps control of business rules and taxes.
- The operator CLI creates coupons, and so does the worker with `WORKER_RUNS=execute` ([ADR-0041](../adr/0041-worker-sends-what-the-gate-allows.md)). The worker also deactivates proven orphan coupons. The API records decisions and never calls Odoo.
- Every coupon creation goes through the safety gate and approval flow first ([safety-gate.md](../specs/safety-gate.md), [agent-state-machine.md](../specs/agent-state-machine.md)). Deactivating an orphan coupon needs proof that its message was not sent ([ADR-0030](../adr/0030-execution-reconciliation-without-resend.md)).

### 3. Retrieval (RAG)

- Finds policy passages to ground model-written messages. Product descriptions come with Tier 4 replies ([ADR-0038](../adr/0038-retrieval-scope-policy-grounding-now-replies-next.md)).
- Sits behind the `Retriever` port. The store is PostgreSQL full-text search plus `pgvector` ([ADR-0015](../adr/0015-postgresql-retrieval-store.md)), with `intfloat/multilingual-e5-large` embeddings at a pinned revision ([F-007](../facts-register.md)).
- Indexes are rebuilt from source data. Odoo stays the source of truth.

## Invariants

| ID | Must always be true | Check |
| :-- | :-- | :-- |
| DC-1 | The engine never writes to the Odoo database. | The worker and the CLI check the role at start (`verify_readonly_role`); `test_read_only_role_cannot_write` (live Odoo only, not in CI); SM-5 on AWS. |
| DC-2 | State changes in Odoo go only through the Odoo API adapter, after the safety gate. | Partly: BND-1 keeps the approval path away from Odoo (`scripts/check_import_boundaries.py`). There is no test yet that only the adapter writes. |
| DC-3 | Only synthetic data reaches cloud LLM and observability services. | LLM: `test_pii_is_masked_before_llm_call` (TM-2, #85). Observability: `test_full_run_telemetry_contains_no_pii` (OBS-2, #126). |

## Not decided yet

- Production (beyond the single-host MVP) ports, protocols, authentication and network layout remain undecided. The MVP layout is in [AWS MVP network](#aws-mvp-network); local POC channel transport is in [ADR-0017](../adr/0017-s4-local-channel-transport.md).
- Odoo version is 19.0 and the API type is JSON-2 with a bearer API key, used locally and on the AWS MVP ([F-001](../facts-register.md), [ADR-0014](../adr/0014-odoo-19-baseline-and-seeding.md)). For the AWS MVP, ports, network layout, and the read-only role are in [AWS MVP network](#aws-mvp-network); production use is still open (Q11).
- The production LLM choice. Claude Haiku `low` is the default and `gpt-6-luna` the backup for now ([ADR-0044](../adr/0044-claude-haiku-is-the-default-model.md)).
