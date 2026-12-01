# AWS session: discount ladder and the fixes of #177 to #180 (#182)

Run on 2026-12-01 from `main` at `16f6fe0` (core revision 18, fingerprint `9f97ecec552a`), the first time this version ran on AWS. Data: [results.json](results.json); smoke: [smoke/summary.md](smoke/summary.md).

## Steps

| Step | Result |
| :-- | :-- |
| Preflight | Stack stopped; service on `core:18`; all four engine containers (`initialize`, `worker`, `approval-api`, `operator`) on `16f6fe0`, image in ECR; Grafana plan empty. No `mvp` Terraform plan was run: nothing in `deploy/terraform/mvp` changed since `a6854ac`. |
| Start | 544 s to `401` through CloudFront (487 s in #133). All 8 long-running containers up, `initialize` and `model-sync` exit 0. |
| Smoke | SM-1..SM-6 pass ([summary](smoke/summary.md)). `telemetry_check` took 4.1 s by its own timer. |
| Grafana test mode | Plans `d69a93ec5c09` (on) and `4bcfe0864c4e` (off), each owner-approved, applied, no drift. |
| Stop | Requested 08:56:47 UTC, about 2.3 h after the start request. **A false alert fired during the stop** (see Findings): "Runtime state is not active", email received. It was inactive again by 09:05:37. All 9 rules were inactive at the reading of 09:11:54 UTC, with the instance stopped. |

## Live checks

| Check | Result |
| :-- | :-- |
| #179 address order | Pass: in `approval-api`, `getaddrinfo` lists 6 IPv6 then 6 IPv4 addresses. |
| #179 first authenticated request | Pass: 1.81 s, 200, no CloudFront 504. The API span took 159 ms (30,080 ms in #133). The API traces show one earlier request since the start, the start script's 401 without a token. |
| #178 primed series | Pass: `unverified` and all five `daily_cap` series exist at 0 for the worker and the API. Stack series 378 running (313 in #133); `aws-mvp` 244 (98 in #133), 32 of them from the telemetry check. |
| #178 fire tests | Pass: "Held run closed unverified" and "Telemetry dropped at the daily cap" fired at 07:54:50; "Held effects above 0" at 07:55:50 (test mode side effect). All three emails received. |
| #180 Langfuse | Pass: `langfuse_exported=3`, no failure count. Read back: 3 observations under the run's trace ID, one `GENERATION`, `gpt-6-luna`, 739 input and 72 output tokens. |
| #193 Agent Observability | Pass: one generation with the same model and tokens, agent `aorte-proposal`, trace ID equal to the run ID. Cost USD 0.000128 by the engine's rates, USD 0.00011 by Grafana's rate card. |
| #177 ladder, run A (model) | Pass: cart USD 750, cost 500, stored percent 15 (the ladder's), gate `needs_approval`, margin 21.6%. Approved by the approver. Executed: one Odoo coupon (15% on the order, active, expires 2026-12-08), one Mailpit message with the same code, one attempt per effect. |
| #177 orphan coupon, run B (fixed) | Pass: Mailpit paused 08:48:23 to 08:48:38; coupon confirmed, message `unknown`, run held. The worker stage resolved it at 08:52:11 (`message_not_sent`, evidence `absent`, actor `reconciler`) and deactivated the coupon (card, program and reward inactive in Odoo). Nothing resent: one attempt per effect, Mailpit still at 1 message. |
| "Held effects above 0", real | Fired 08:50:50 for run B (held 08:48:36); firing and resolved emails received. |
| Grafana `increase()` | One event each for `message_not_sent` and `coupon_deactivated`; `increase()` reads 1.03 (extrapolation), the counter is exactly 1. |

## Not checked

- The address family the JWKS connection used (only the order and the result were measured).
- Name rehydration in a delivered message (run A's message has no name, run B's was not sent); Arabic; Telegram; a retry; the admin resolve path; `decision_rejected`.
- "Worker scan is stale".
- The message subject is the fixed review subject, not a product subject.
- The operator's memory peak: the sampler read 361 MiB (2,133 in #133), but the proposal took 13 s and the peak may have been missed. Not reported as an improvement.

## Findings

- #227 confirmed live: the email states no expiry, Odoo holds 2026-12-08.
- #221 confirmed live: `run_events` of an operator-run execution name `worker`.
- #231: a scan of 12 carts counted 9 skips and 0 created; run `99908248` (2026-11-20) is still `evaluating_policy` and blocks its customer. #232: a cart gets one run ever (the scan's idempotency key has no time part). This session planned a one-off `CAMPAIGN_COOLDOWN_DAYS=1` scan; it created nothing, so two new synthetic customers were created through the JSON-2 API with a normal cooldown (`scripts/erp_session_carts.py`).
- #233: **a normal stop fires "Runtime state is not active".** At 08:56:48 UTC the shutdown stopped `engine-db` before the worker; the worker logged "runtime state unreadable; treating the engine as halted" and exported `halted`=1 as its last sample (last `active` sample 08:56:24). The rule saw that value from 08:57:00 to 09:01:30 (Prometheus keeps the last sample for about 5 minutes), longer than its 1 minute `for`, so it fired. The engine was never halted: the stored state was `active` before the stop, and reading an unreadable state as halted is the intended fail-closed behavior (KS-6). OBS-19 says the rules stay quiet while the stack is stopped; this one does not during the stop. Whether earlier stops fired it is unknown: #133 read the rules only 12 minutes after its stop.
- #230: `scripts/tf_safe.sh` is mode 644, so the documented direct call fails; it was run through `bash`.
- Sign-in on WSL2: the Cognito redirect to `localhost:8765` timed out from Windows (Windows tries `::1` first; the helper listens on `127.0.0.1`). A browser inside WSL works (runbook).
- For #229: the Grafana knowledge graph app is enabled (1.37.0) and has 274 series of its own; the stack rose from 378 to 605 series during the session, while Grafana's docs say "typically add 5% to 10%". No series has `service.namespace`. Within the 10,000 free series.

## Test changes

Reverted: alert test mode, email consent of customers 49 and 50, Mailpit pause. Left in place (synthetic): customers 49 and 50, carts 44 and 45, coupon card 1 (active until 2026-12-08), coupon card 2 (inactive), one Mailpit message.

## Cost

About 2.3 h at USD 0.0376 per hour (F-076), about USD 0.09, plus one model call at USD 0.000128. No payment method on Grafana or Langfuse.
