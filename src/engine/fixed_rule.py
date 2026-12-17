"""Zero-LLM deterministic fixed-rule proposal (#87, ADR-0022, spec EV-5 and KS-4).

The fallback is a fixed reminder that carries the discount ladder's offer (#177, ADR-0035;
it was always 0% before). It is built as an ordinary `OfferProposal` and goes through the same
`Gate`, consent, allowlist, PII tokens, and approval path as a model proposal; the gate
re-checks the percent against the ladder. No LLM call.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Literal

from engine.coupon_code import coupon_code_for_run
from engine.odoo import AbandonedCart, cart_to_proposal_inputs
from engine.policy import OfferProposal

FIXED_SCHEMA = "fixed-rule-v1"
Language = Literal["en", "ar"]

# Name-free on purpose: a cart without a customer name must still get a valid reminder.
FIXED_REMINDERS: Mapping[str, str] = {
    "en": "Your cart is still waiting for you. Come back whenever you are ready.",
    "ar": "سلتك ما زالت بانتظارك. عد إليها متى كنت جاهزا.",
}


_MONTHS: Mapping[str, tuple[str, ...]] = {
    "en": (
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    ),
    "ar": (
        "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
        "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
    ),
}  # fmt: skip


def coupon_expiry_text(language: str, expires: date) -> str:
    """The sentence with the coupon's last valid day (#227); the month is a word, not a number."""
    day = f"{expires.day} {_MONTHS[language][expires.month - 1]} {expires.year}"
    return f"Valid until {day}." if language == "en" else f"صالح حتى {day}."


def with_coupon_line(
    message: str, language: str, percent: Decimal, run_id: str, expires: date | None
) -> str:
    """Append the coupon line for a discount above 0 (the code is derived from the run ID).

    The same line for the model path and the fallback, so the percent the customer reads is
    always the stored one (SG-10 re-checks it in the gate).
    """
    if percent <= 0:
        return message
    if expires is None:
        raise ValueError("a coupon line needs the expiry date")
    code = coupon_code_for_run(run_id)
    shown = format(percent, "f")
    footer = (
        f"Coupon code for {shown}% discount: {code}"
        if language == "en"
        else f"رمز خصم {shown}%: {code}"
    )
    return f"{message}\n\n{footer}\n{coupon_expiry_text(language, expires)}"


def build_fixed_offer(
    run_id: uuid.UUID,
    cart: AbandonedCart,
    language: Language,
    *,
    message: str | None = None,
    discount_percent: Decimal = Decimal(0),
    coupon_expires: date | None = None,
) -> OfferProposal:
    """Build the fixed reminder for a cart with the ladder's `discount_percent` (#177).

    `message` lets a caller use its own template. A discount adds the coupon line and needs
    `coupon_expires`.
    """
    if language not in FIXED_REMINDERS:
        raise ValueError("fixed reminders exist only for en and ar")
    if not cart.lines:
        raise ValueError("a fixed reminder needs a cart with lines")
    if not discount_percent.is_finite() or discount_percent < 0:
        raise ValueError("invalid fixed discount")
    total, cost = cart_to_proposal_inputs(cart)
    text = FIXED_REMINDERS[language] if message is None else message
    return OfferProposal(
        run_id=str(run_id),
        customer_id=str(cart.partner_id),
        cart_id=str(cart.order_id),
        cart_owner_id=str(cart.partner_id),
        category=cart.lines[0].category,
        currency=cart.currency,
        eligible_total=total,
        eligible_unit_cost_total=cost,
        proposed_discount_percent=discount_percent,
        customer_message=with_coupon_line(
            text, language, discount_percent, str(run_id), coupon_expires
        ),
        language=language,
        coupon_expires=coupon_expires if discount_percent > 0 else None,
    )
