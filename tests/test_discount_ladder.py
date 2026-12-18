"""#177, ADR-0035: the deterministic discount ladder and the gate check that enforces it.

Hermetic: no database, no model. The proposal and fallback paths are tested with the ladder
in tests/test_agent_proposal.py and tests/test_fallback_and_breaker.py.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from engine.fixed_rule import with_coupon_line
from engine.gate_ledger import InMemoryGateLedger
from engine.policy import (
    DEFAULT_HARD_CAP_PERCENT,
    Gate,
    GateConfig,
    GateConfigError,
    LadderStep,
    OfferProposal,
    Outcome,
    Reason,
    evaluate,
    ladder_percent,
    parse_ladder,
)

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
DEMO = '{"100": "5", "250": "10", "500": "15"}'  # owner demo values (2026-11-29)
ENV = {
    "GATE_TIMEZONE": "Asia/Riyadh",
    "GATE_CURRENCY": "USD",
    "GATE_DAILY_BUDGET": "100000",
    "GATE_CATEGORY_MIN_MARGINS": '{"decor": "0.20"}',
    "GATE_OFFER_LADDER": DEMO,
}
CONFIG = GateConfig.from_env(ENV)


def offer(total: str, cost: str, percent: str, message: str | None = None) -> OfferProposal:
    return OfferProposal(
        run_id="run-1",
        customer_id="cust-1",
        cart_id="cart-1",
        cart_owner_id="cust-1",
        category="decor",
        currency="USD",
        eligible_total=Decimal(total),
        eligible_unit_cost_total=Decimal(cost),
        proposed_discount_percent=Decimal(percent),
        customer_message=message,
    )


def test_ladder_setting_is_required_and_validated() -> None:
    """Fail closed (SG-7): no ladder, or a malformed one, stops the gate config."""
    without = {k: v for k, v in ENV.items() if k != "GATE_OFFER_LADDER"}
    with pytest.raises(GateConfigError, match="GATE_OFFER_LADDER must be set"):
        GateConfig.from_env(without)
    for raw in (
        "nope",
        "[]",
        '{"0": "5"}',  # a threshold must be above 0
        '{"100": "0"}',  # a step must offer something
        '{"100": "16"}',  # above the hard cap
        '{"100": "10", "250": "5"}',  # percents must rise
        '{"100": "x"}',
    ):
        with pytest.raises(GateConfigError):
            GateConfig.from_env({**ENV, "GATE_OFFER_LADDER": raw})
    # A tightened hard cap also limits the ladder.
    with pytest.raises(GateConfigError, match="hard cap"):
        GateConfig.from_env({**ENV, "GATE_HARD_CAP_PERCENT": "11"})
    assert parse_ladder("{}", DEFAULT_HARD_CAP_PERCENT) == ()  # no offers
    assert CONFIG.offer_ladder == (
        LadderStep(Decimal(100), Decimal(5)),
        LadderStep(Decimal(250), Decimal(10)),
        LadderStep(Decimal(500), Decimal(15)),
    )


@pytest.mark.parametrize(
    ("total", "expected"),
    [("99.99", "0"), ("100", "5"), ("249.99", "5"), ("250", "10"), ("499.99", "10"),
     ("500", "15"), ("5000", "15")],
)  # fmt: skip
def test_ladder_step_follows_the_eligible_total(total: str, expected: str) -> None:
    cost = Decimal(total) * Decimal("0.4")  # a margin far above the 20% floor
    assert ladder_percent(CONFIG, Decimal(total), cost, "decor") == Decimal(expected)


def test_ladder_step_is_lowered_until_the_margin_floor_holds() -> None:
    # USD 500, floor 0.20. At 15% the price is 425; at 10% 450; at 5% 475.
    assert ladder_percent(CONFIG, Decimal(500), Decimal(300), "decor") == 15  # 0.294
    assert ladder_percent(CONFIG, Decimal(500), Decimal(350), "decor") == 10  # 0.176 -> 0.222
    assert ladder_percent(CONFIG, Decimal(500), Decimal(370), "decor") == 5  # 0.178 -> 0.221
    assert ladder_percent(CONFIG, Decimal(500), Decimal(380), "decor") == 0  # 0.2 is not above
    # No floor for the category, no cost, a negative cost, or no ladder: no offer.
    assert ladder_percent(CONFIG, Decimal(500), Decimal(100), "other") == 0
    assert ladder_percent(CONFIG, Decimal(500), None, "decor") == 0
    assert ladder_percent(CONFIG, Decimal(500), Decimal(-1), "decor") == 0
    assert (
        ladder_percent(replace(CONFIG, offer_ladder=None), Decimal(500), Decimal(1), "decor") == 0
    )


def test_gate_accepts_only_the_ladder_value() -> None:
    """ADR-0035 decision 6: a non-zero discount must be the ladder's value for the cart."""
    ledger = InMemoryGateLedger()
    assert evaluate(offer("300", "100", "10"), CONFIG, now=NOW, ledger=ledger).outcome is (
        Outcome.AUTO_APPROVE
    )
    for wrong in ("5", "15", "12"):
        decision = evaluate(offer("300", "100", wrong), CONFIG, now=NOW, ledger=ledger)
        assert decision.outcome is Outcome.REJECT, wrong
        assert Reason.DISCOUNT_NOT_LADDER in decision.reasons
    # A 0% reminder moves no money and is always allowed (a mixed-category cart, for example).
    assert evaluate(offer("300", "100", "0"), CONFIG, now=NOW, ledger=ledger).outcome is (
        Outcome.AUTO_APPROVE
    )


def test_top_step_always_needs_a_human_and_keeps_every_cap() -> None:
    """15% is above auto-approve (SG-3): the gate asks a human; approval waives no cap."""
    gate = Gate(CONFIG, InMemoryGateLedger())
    top = offer("500", "200", "15")
    assert gate.evaluate(top, now=NOW).outcome is Outcome.NEEDS_APPROVAL
    assert gate.offer_percent(Decimal(500), Decimal(200), "decor") == 15
    with pytest.raises(Exception, match="human_approval_required"):
        gate.issue_approval(top, now=NOW)
    assert gate.issue_approval(top, now=NOW, human_approved=True).discount_amount == 75
    # A budget too small for the ladder's offer still blocks it.
    small = Gate(GateConfig.from_env({**ENV, "GATE_DAILY_BUDGET": "50"}), InMemoryGateLedger())
    with pytest.raises(Exception, match="daily_budget_exhausted"):
        small.issue_approval(top, now=NOW, human_approved=True)


EXPIRES = date(2026, 12, 24)


def test_message_must_state_the_stored_percent() -> None:
    """SG-10 with the ladder: the coupon line states the stored percent; another one fails."""
    good = with_coupon_line("Your cart is waiting.", "en", Decimal(10), "run-1", EXPIRES)
    assert "Coupon code for 10% discount: RET-" in good
    assert evaluate(offer("300", "100", "10", good), CONFIG, now=NOW).outcome is (
        Outcome.AUTO_APPROVE
    )
    bad = with_coupon_line("Enjoy 50% off today.", "en", Decimal(10), "run-1", EXPIRES)
    decision = evaluate(offer("300", "100", "10", bad), CONFIG, now=NOW)
    assert decision.outcome is Outcome.REJECT
    assert Reason.UNSUPPORTED_DISCOUNT_CLAIM in decision.reasons
    arabic = with_coupon_line("سلتك بانتظارك.", "ar", Decimal(5), "run-1", EXPIRES)
    assert "رمز خصم 5%: RET-" in arabic
    assert with_coupon_line("Your cart is waiting.", "en", Decimal(0), "run-1", None) == (
        "Your cart is waiting."
    )
