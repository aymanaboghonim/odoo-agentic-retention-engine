"""CR-1 and CR-4 (docs/specs/contact-rules.md): hours, settings and the coupon expiry text."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from engine.contact_rules import ContactRules
from engine.fixed_rule import coupon_expiry_text, with_coupon_line
from engine.odoo import (
    OdooApiError,
    OdooConfigError,
    OdooCouponCreator,
    OrderAmounts,
    coupon_days_from_env,
)
from engine.policy import OfferProposal
from engine.proposal import CONTACT

ENV = {
    "CONTACT_ALLOWED_HOURS": "10-20",
    "GATE_TIMEZONE": "Asia/Riyadh",
    "CAMPAIGN_COOLDOWN_DAYS": "7",
}


@pytest.mark.parametrize(
    ("utc", "customer", "allowed"),
    [
        ("06:59", None, False),  # 09:59 in Riyadh, the shop
        ("07:00", None, True),  # 10:00
        ("16:59", None, True),  # 19:59
        ("17:00", None, False),  # 20:00
        ("17:00", "", False),
        ("17:00", "Africa/Cairo", True),  # 19:00 for this customer
        ("07:00", "Africa/Cairo", False),  # 09:00
        ("07:00", "America/New_York", False),  # 02:00, but 10:00 in the shop
        ("15:00", "America/New_York", True),  # 10:00
        ("12:00", "Not/AZone", False),
        ("12:00", "../etc/passwd", False),
    ],
)
def test_contact_hours_use_the_customer_clock(
    utc: str, customer: str | None, allowed: bool
) -> None:
    """CR-1: the customer's timezone decides, else the shop's; an unknown one is refused."""
    now = datetime.fromisoformat(f"2026-12-17T{utc}:00+00:00")
    assert ContactRules.from_env(ENV).allows(now, customer) is allowed


def test_contact_rules_have_no_defaults() -> None:
    """CR-5: a missing or invalid setting stops the ERP execution path."""
    for changes in (
        {"CONTACT_ALLOWED_HOURS": ""},
        {"CONTACT_ALLOWED_HOURS": "20-10"},
        {"CONTACT_ALLOWED_HOURS": "10-10"},
        {"CONTACT_ALLOWED_HOURS": "10-25"},
        {"CONTACT_ALLOWED_HOURS": "10:00-20:00"},
        {"GATE_TIMEZONE": ""},
        {"GATE_TIMEZONE": "Riyadh"},
        {"CAMPAIGN_COOLDOWN_DAYS": ""},
        {"CAMPAIGN_COOLDOWN_DAYS": "0"},
    ):
        with pytest.raises(ValueError):
            ContactRules.from_env({**ENV, **changes})
    with pytest.raises(ValueError, match="timezone-aware"):
        ContactRules.from_env(ENV).allows(datetime(2026, 12, 17, 12), None)


def test_coupon_line_states_the_expiry_in_both_languages() -> None:
    """CR-4: the last valid day is in the message and does not look like a phone number."""
    day = date(2026, 12, 24)
    english = with_coupon_line("Your cart is waiting.", "en", Decimal(5), "run-1", day)
    arabic = with_coupon_line("سلتك بانتظارك.", "ar", Decimal(5), "run-1", day)
    assert english.endswith("\nValid until 24 December 2026.")
    assert arabic.endswith("\nصالح حتى 24 ديسمبر 2026.")
    for month in range(1, 13):
        for language in ("en", "ar"):
            assert not CONTACT.search(coupon_expiry_text(language, date(2026, month, 24)))
    with pytest.raises(ValueError, match="expiry"):
        with_coupon_line("Your cart is waiting.", "en", Decimal(5), "run-1", None)


def test_odoo_coupon_gets_the_approved_expiry() -> None:
    """CR-4: Odoo stores the date from the approved proposal; a past or missing date is refused."""
    created: list[dict[str, Any]] = []

    class Client:
        currency = "USD"

        def order_amounts(self, order_id: int, *, partner_id: int) -> OrderAmounts:
            assert (order_id, partner_id) == (1, 9)
            return OrderAmounts(1, self.currency, Decimal(100), Decimal(115))

        def create_coupon(self, **values: Any) -> Any:
            created.append(values)
            return type("Ref", (), {"code": values["code"]})

    class Approval:
        run_id = "run-1"
        discount_amount = Decimal(5)

    def offer(expires: date | None) -> OfferProposal:
        return OfferProposal(
            "run-1", "9", "1", "9", "decor", "USD", Decimal(100), Decimal(40), Decimal(5),
            coupon_expires=expires,
        )  # fmt: skip

    creator = OdooCouponCreator(Client())  # type: ignore[arg-type]
    creator.create(Approval(), offer(date(2999, 1, 1)))  # type: ignore[arg-type]
    assert created[0]["expires"] == date(2999, 1, 1)
    # OA-8: the approved amount with tax, in the currency of the cart.
    assert (created[0]["max_amount"], created[0]["currency_id"]) == (Decimal("5.75"), 1)
    for bad in (None, datetime.now(UTC).date(), date(2026, 1, 1)):
        with pytest.raises(OdooApiError, match="expiry"):
            creator.create(Approval(), offer(bad))  # type: ignore[arg-type]
    Client.currency = "EUR"
    with pytest.raises(OdooApiError, match="currency"):
        creator.create(Approval(), offer(date(2999, 1, 1)))  # type: ignore[arg-type]
    assert len(created) == 1
    assert coupon_days_from_env({}) == 7 and coupon_days_from_env({"ODOO_COUPON_DAYS": "3"}) == 3
    for raw in ("0", "soon"):
        with pytest.raises(OdooConfigError):
            coupon_days_from_env({"ODOO_COUPON_DAYS": raw})


def test_shop_timezone_is_used_for_no_customer_timezone() -> None:
    rules = ContactRules(10, 20, ZoneInfo("America/New_York"), 7)
    assert rules.allows(datetime(2026, 12, 17, 15, tzinfo=UTC), None)
