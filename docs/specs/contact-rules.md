# Spec: Contact rules at send time

- Issue: #227 (closes TD-12)
- ADRs: [ADR-0035](../adr/0035-deterministic-discount-ladder.md), [ADR-0039](../adr/0039-operator-started-execution-in-the-mvp.md)
- Parent: [gated execution](gated-execution.md), [privacy and consent](privacy-consent-retention.md)
- Owner decision (2026-12-17): send only from 10:00 to 20:00 on the customer's clock; use the shop's timezone when the customer has none in Odoo

## Purpose

`policies/synthetic.json` tells the customer-facing text to respect contact hours, contact frequency and coupon terms. Code must enforce these rules before a message goes out, in every mode.

## Scope and non-goals

Scope: ERP runs, for model, fixed and fallback proposals. Synthetic runs go only to a test destination that the operator confirmed, so the hours and the cooldown do not apply to them; the coupon expiry does.

Non-goals: starting a send automatically when the hours open (the worker does it, [spec](worker-execution.md)); per-customer hours; checking the tone of a model message.

## Invariants

| ID | Must always be true | Check |
| :-- | :-- | :-- |
| CR-1 | An ERP message is sent only inside `CONTACT_ALLOWED_HOURS` on the customer's clock: the timezone stored in Odoo (`F-113`), else `GATE_TIMEZONE`. A stored timezone that the system does not know is refused. A refused run is not changed, so it can run later. | `test_contact_hours_use_the_customer_clock`, `test_send_outside_contact_hours_waits` |
| CR-2 | The hours and the cooldown are checked before the claim, and again before the coupon and before the message. | `test_hours_are_checked_again_before_each_effect` |
| CR-3 | No message goes out when another run of the same customer sent one, or may have sent one, inside `CAMPAIGN_COOLDOWN_DAYS`. Only `not_sent` proves that nothing went out. | `test_cooldown_is_checked_again_before_the_send` |
| CR-4 | A message with a coupon states its last valid day in the message's language, and Odoo stores exactly that date. The date is fixed in the proposal, so the approver sees it. A missing date, or one that is not after today, is refused. | `test_coupon_line_states_the_expiry_in_both_languages`, `test_odoo_coupon_gets_the_approved_expiry`, `test_coupon_expiry_must_be_stated_and_in_the_future` |
| CR-5 | The hours, the shop's timezone and the cooldown have no default. A missing or invalid value stops ERP execution. | `test_contact_rules_have_no_defaults` |

## Behavior

- `CONTACT_ALLOWED_HOURS=10-20` means 10:00 to 19:59. Hours are whole and do not cross midnight.
- Outside the hours, `erp_cli execute` fails with a reason and the run stays `evaluating_policy`. Its approval can still expire (AA-5).
- Inside the cooldown, the run is rejected with `execution_cooldown_rejected`, because a message has already gone out.
- When a check fails after the claim, the run fails with `execution_contact_revalidation_failed`. If that happens after the coupon was created, the coupon stays in Odoo until it expires; no message carries its code.
- The coupon is valid for `ODOO_COUPON_DAYS` (default 7) from the day of the proposal, in UTC. A late approval therefore leaves the customer fewer days.
- A proposal stored before this change has no expiry date, so its fingerprint no longer matches and it is refused. Create a new one.

## Which policies does code enforce?

| Policy in `policies/synthetic.json` | Enforced by |
| :-- | :-- |
| Consent | PR-1, at the scan and before each effect |
| Contact frequency | PR-5 at the scan, CR-3 before each effect |
| Allowed local hours | CR-1, CR-2 |
| Coupon terms: discount | SG-1 to SG-14 |
| Coupon terms: expiry | CR-4 |
| Message tone | Not enforced for model text. Fixed text is static. |

`policy_sources` in a stored proposal lists the policy passages that the **model** received. Fixed and fallback proposals record an empty list, because no model read a policy. The same code-enforced rules apply to them.

## Risks

- Two executions of the same customer at the same moment can both pass the cooldown check. Closed in #220: executions of one customer are serialized (WE-3 in the [worker spec](worker-execution.md)).
- Odoo fills a new partner's timezone from the context of whoever creates the record (`F-113`), so it can be wrong for a customer that staff entered by hand.
