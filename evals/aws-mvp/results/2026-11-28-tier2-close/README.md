# Tier 2 close: the one AWS session (#133)

Run on 2026-11-28 from `main` at `a6854ac` (all of Tier 2 merged: #126..#132, #134, #135, #163, #165, #166, #130). Data: [results.json](results.json); smoke: [smoke/summary.md](smoke/summary.md).

## Steps

| Step | Result |
| :-- | :-- |
| Terraform `mvp` | Plan `58750e11c33a` (owner-approved): ECR repository `alloy` and its lifecycle policy, SSM `engine-monitor-password` and `odoo-monitor-password`, `expire-reports` (90 days) on the backups bucket, core task definition replaced (new `alloy` container, restart policy, `RECONCILE_*`, APM, worker Odoo access). Applied, no drift. |
| Deploy | Run 46150625665, owner-approved; evaluation gate passed with the #156 override reason; core revision 17 (`a6854ac`) registered while stopped; log has 0 account ID matches. |
| Start | 8 min 7 s to `core service running == desired`; API 401 through CloudFront. All 10 containers as expected (8 running, `initialize` and `model-sync` exit 0). |
| Smoke | SM-1..SM-6 pass ([summary](smoke/summary.md)). The first try timed out: the first authenticated request after a start waits about 30 s (#179). |
| Stop | 18:18 UTC; about 4.5 h running. All 8 rules `inactive` at 18:30 (12 min after the stop). |

## Live checks

| Check | Result |
| :-- | :-- |
| Host metrics (Alloy, #165) | `node_load1`, CPU, memory, disk arrive (`service_name=aorte-alloy`). Host memory available: 2,779 MiB idle, lowest 1,264 MiB (during `propose`). |
| Container metrics (#165) | 8 containers report memory, CPU, network, restarts. Peaks: operator 2,133 MiB (embedding model load in `propose`), odoo 158, approval-api 112, alloy **87.7 MiB** (limit 128; local peak was 75), worker 78, odoo-db 76, engine-db 61, mailpit 24. |
| PostgreSQL metrics (#166) | `pg_up` = 1 for `engine-db` and `odoo-db`. |
| APM (#134) | `http_server_request_duration` histogram and DB spans from the host; the API trace of a slow request showed a 30,080 ms outbound GET then 8 ms of SQL (#179). |
| Restart policy (#165) | `docker kill` of the worker at 13:59:25: restarted in place in about 1 s (same Docker container, same task ID); `aorte_container_restarts{aorte_container="worker"}` = 1 (Docker's own `RestartCount` stays 0: the ECS agent restarts it). `dependsOn` is not re-checked on a restart (the worker came back although `initialize` had exited long before). |
| Failed health check | `docker pause` of `odoo-db` (an essential container with a health check) at 16:40:34: ECS stopped the **whole task** at 16:42:44 (`stopCode=ServiceSchedulerInitiated`, `Task failed container health checks`, unhealthy `odoo-db`) and the service started a new one (running again by about 17:00). Data on host volumes kept. |
| Reconciliation (#132) | Mailpit paused at 14:56:05; `execute` of run B (`aced63ba`) and run C (`55723910`) ended `message outcome is unknown` (held, 1 attempt each). Admin decision for C (`not_sent`, attestation) recorded 16:19:40. Mailpit unpaused 16:20:10. Worker stage at 16:22:26: `resolutions=message_not_sent:2`. Audit (`run_events`): B by `reconciler` (basis evidence, evidence `absent`), C by the admin's Cognito subject (basis attestation, evidence `absent`, decision `applied`); a viewer's resolve was refused with 403 and audited (`reconcile_resolve_refused`, roles `["viewer"]`). Nothing was sent twice. Run A (`99908248`, from 2026-11-20) was refused at `execute` because its cart is no longer abandoned. |
| Coupon deactivation | **Not exercised.** No live proposal had a discount (fixed rule 0% by design; the model chose none on 2 of 2 carts), so no coupon existed. Covered by hermetic tests (REC-7); product gap #177. |
| Grafana-to-Langfuse link (#139) | Grafana has both `aorte.llm.call` spans (14:05, 14:43); Langfuse has the run C trace (execution spans) but **no generation**: the `propose` spans never reached Langfuse (#180). |
| Alert emails (#163) | Fired and emailed (owner confirmed): "Held effects above 0" (real held runs), "Worker reports no data" (worker paused 16:29:25, firing 16:40:17: 5 min `for` plus about 5 min staleness). Fired: "Runtime state is not active" (`fallback_fixed_rule` at 18:13:59, firing 18:16:06, `active` again 18:16:09). Test mode (plans `8a0059c9e336` on, `39e47ce14f7d` off, both applied, no drift): "Held effects" fired; "Held run closed unverified" and "Telemetry dropped at the daily cap" **could not fire** (no series with those label values, #178). "Worker scan is stale" **not fired**: pausing `odoo-db` replaces the task first (see above). |
| Billing job (#130, #175) | Today's spend comes from the two proposals; the 2026-11-29 06:23 UTC scheduled run measures it (#175). |

## Telemetry volume against the free allowances

| Signal | Measured | Allowance |
| :-- | :-- | :-- |
| Grafana active series | 313 in the stack (98 `aws-mvp`: worker 50, Alloy 23, approval-api 2, other 23) | 10k active series (`F-011`) |
| Grafana traces | about 5,000 spans in about 4.5 h (worker 3,834, approval-api 777, operator 392) | 50 GB per month (`F-011`) |
| Langfuse units | under 10 observations for `aws-mvp` (execution spans, SM-6 check event) | 50k units per month (`F-010`) |
| Dropped telemetry | 60 attribute values filtered by the allowlist (worker 34, API 26); 0 at a cap | — |

## Cost

About 4.5 h at USD 0.0376 per hour (F-076), about USD 0.17, plus 2 model calls (estimated under USD 0.01). Cost Explorer shows the day after about 24 h. Stopped state: about USD 2.65 per month. No payment method on Grafana or Langfuse.

## Test changes, all reverted

- The approver user was in the Cognito `admin` group from 14:55 to 18:16 (owner decision), removed after; `admin` has 0 users.
- Synthetic customer 47 (`no-consent` fixture) got email consent for the coupon try (`issue-133-coupon-test`), revoked after.
- Runtime state back to `active` (version 3); alert test mode off.

## Findings

- #177: an ERP run never creates a coupon in practice (discount source undecided).
- #178: counters start a series only at their first event, so `increase()` misses it and rules filtered on an unseen label value never fire.
- #179: the first authenticated request after a start waits about 30 s (JWKS fetch on the IPv6-only host): CloudFront 504 although the request completes.
- #180: `propose` spans from the operator container do not reach Langfuse.
- Runbook: "Worker scan is stale" needs another trigger than pausing `odoo-db` (fixed in [grafana runbook](../../../../docs/runbooks/grafana.md)).
- Session slips (no effect outside this machine): the Langfuse key file was printed once into the local session transcript (owner rotates the keys), and the AWS account ID once without redaction.
