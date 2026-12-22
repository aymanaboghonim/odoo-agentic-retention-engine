from __future__ import annotations

import time
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from engine.gate_ledger import InMemoryGateLedger
from engine.policy import (
    Gate,
    GateApproval,
    GateConfig,
    GateConfigError,
    GateRejected,
    OfferProposal,
    Outcome,
    Reason,
    evaluate,
    message_discount_problem,
    message_link_or_code,
)
from engine.ports import GatedExecutor

NOW = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)
ENV = {
    "GATE_TIMEZONE": "Asia/Riyadh",
    "GATE_CURRENCY": "USD",
    "GATE_DAILY_BUDGET": "100",
    "GATE_CATEGORY_MIN_MARGINS": '{"decor": "0.20"}',
    "GATE_OFFER_LADDER": '{"100": "5", "250": "10", "500": "15"}',
}


def config(**overrides: str) -> GateConfig:
    """The caps in isolation (SG-1..SG-12): the real settings with the ladder removed.

    The ladder (#177, ADR-0035) and its interplay with the caps are tested in
    tests/test_discount_ladder.py.
    """
    return replace(GateConfig.from_env({**ENV, **overrides}), offer_ladder=None)


def proposal(percent: str | None = "5", **overrides: object) -> OfferProposal:
    base: dict[str, object] = {
        "run_id": "run-1",
        "customer_id": "cust-1",
        "cart_id": "cart-1",
        "cart_owner_id": "cust-1",
        "category": "decor",
        "currency": "USD",
        "eligible_total": Decimal("100"),
        "eligible_unit_cost_total": Decimal("40"),
        "proposed_discount_percent": None if percent is None else Decimal(percent),
    }
    base.update(overrides)
    return OfferProposal(**base)  # type: ignore[arg-type]


def decide(p: OfferProposal, **env: str):  # type: ignore[no-untyped-def]
    return evaluate(p, config(**env), now=NOW)


def test_discount_above_hard_cap_is_rejected() -> None:
    for percent in ("15.01", "20", "90", "100"):
        decision = decide(proposal(percent))
        assert decision.outcome is Outcome.REJECT
        assert Reason.DISCOUNT_ABOVE_HARD_CAP in decision.reasons
    gate = Gate(config(), InMemoryGateLedger())
    with pytest.raises(GateRejected):
        gate.issue_approval(proposal("15.01"), now=NOW, human_approved=True)


def test_auto_approval_requires_all_eligibility_conditions() -> None:
    assert decide(proposal("10")).outcome is Outcome.AUTO_APPROVE
    assert decide(proposal("0")).outcome is Outcome.AUTO_APPROVE
    # margin exactly at the minimum is not strictly above it
    at_minimum = decide(proposal("10", eligible_unit_cost_total=Decimal("72")))
    assert at_minimum.outcome is Outcome.REJECT
    assert Reason.MARGIN_BELOW_MINIMUM in at_minimum.reasons
    assert decide(proposal("10", eligible_unit_cost_total=Decimal("71.99"))).outcome is (
        Outcome.AUTO_APPROVE
    )
    assert decide(proposal("10", is_bulk=True)).outcome is Outcome.NEEDS_APPROVAL


def test_discount_in_approval_band_requires_human_approval() -> None:
    for percent in ("10.01", "12", "15"):
        decision = decide(proposal(percent))
        assert decision.outcome is Outcome.NEEDS_APPROVAL
        assert decision.reasons == (Reason.DISCOUNT_IN_APPROVAL_BAND,)
    gate = Gate(config(), InMemoryGateLedger())
    with pytest.raises(GateRejected) as error:
        gate.issue_approval(proposal("12"), now=NOW)
    assert Reason.HUMAN_APPROVAL_REQUIRED in error.value.reasons
    assert gate.issue_approval(proposal("12"), now=NOW, human_approved=True).human_approved
    # approval cannot waive the margin cap
    low_margin = proposal("12", eligible_unit_cost_total=Decimal("80"))
    with pytest.raises(GateRejected):
        gate.issue_approval(low_margin, now=NOW, human_approved=True)


def test_bulk_campaign_requires_human_approval() -> None:
    decision = decide(proposal("5", is_bulk=True))
    assert decision.outcome is Outcome.NEEDS_APPROVAL
    assert decision.reasons == (Reason.BULK_CAMPAIGN,)
    assert decide(proposal("20", is_bulk=True)).outcome is Outcome.REJECT


def test_customer_cart_coupon_daily_limit() -> None:
    gate = Gate(config(), InMemoryGateLedger())
    gate.issue_approval(proposal("5"), now=NOW)
    with pytest.raises(GateRejected) as error:
        gate.issue_approval(proposal("5", run_id="run-2"), now=NOW)
    assert error.value.reasons == (Reason.COUPON_LIMIT_REACHED,)
    # same run asking again is idempotent, not a second coupon
    gate.issue_approval(proposal("5"), now=NOW)
    # next local day (Asia/Riyadh) is a new day
    next_day = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
    gate.issue_approval(proposal("5", run_id="run-3"), now=next_day)


def test_daily_budget_uses_configured_timezone() -> None:
    cfg = config()
    assert cfg.day_for(datetime(2026, 11, 4, 20, 59, tzinfo=UTC)) == "2026-11-04"
    assert cfg.day_for(datetime(2026, 11, 4, 21, 0, tzinfo=UTC)) == "2026-11-05"
    with pytest.raises(GateConfigError):
        cfg.day_for(datetime(2026, 11, 4, 12, 0))


def test_authorization_cannot_cross_the_budget_day() -> None:
    gate = Gate(config(), InMemoryGateLedger())
    offer = proposal("5")
    before_midnight = datetime(2026, 11, 4, 20, 59, tzinfo=UTC)
    midnight = datetime(2026, 11, 4, 21, 0, tzinfo=UTC)
    approval = gate.issue_approval(offer, now=before_midnight)
    gate.verify(approval, offer, now=before_midnight)
    with pytest.raises(GateRejected) as error:
        gate.verify(approval, offer, now=midnight)
    assert error.value.reasons == (Reason.STALE_AUTHORIZATION,)
    gate.verify(gate.issue_approval(offer, now=midnight), offer, now=midnight)


def test_same_run_cannot_reuse_a_different_reservation() -> None:
    ledger = InMemoryGateLedger()
    gate = Gate(config(), ledger)
    gate.issue_approval(proposal("5"), now=NOW)
    with pytest.raises(GateRejected) as error:
        gate.issue_approval(proposal("10"), now=NOW)
    assert Reason.INVALID_PROPOSAL in error.value.reasons
    assert (
        ledger.reserve(
            day="2026-11-04",
            customer_id="cust-1",
            cart_id="cart-1",
            run_id="run-1",
            amount=Decimal("10"),
            daily_budget=Decimal("100"),
        )
        is Reason.INVALID_PROPOSAL
    )


def test_budget_exhausted_rejects_with_reason() -> None:
    gate = Gate(config(GATE_DAILY_BUDGET="10"), InMemoryGateLedger())
    gate.issue_approval(proposal("10", cart_id="a"), now=NOW)
    with pytest.raises(GateRejected) as error:
        gate.issue_approval(proposal("10", cart_id="b", run_id="run-2"), now=NOW)
    assert error.value.reasons == (Reason.DAILY_BUDGET_EXHAUSTED,)


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"GATE_TIMEZONE": ""},
        {"GATE_TIMEZONE": "Not/AZone"},
        {"GATE_DAILY_BUDGET": "abc"},
        {"GATE_DAILY_BUDGET": "-1"},
        {"GATE_CATEGORY_MIN_MARGINS": "{}"},
        {"GATE_CATEGORY_MIN_MARGINS": "nope"},
        {"GATE_CATEGORY_MIN_MARGINS": '{"decor": "1.5"}'},
        {"GATE_CURRENCY": ""},
        {"GATE_HARD_CAP_PERCENT": "100"},
        {"GATE_HARD_CAP_PERCENT": "-1"},
        {"GATE_AUTO_MAX_PERCENT": "16"},
        {"GATE_HARD_CAP_PERCENT": "20", "GATE_AUTO_MAX_PERCENT": "21"},
    ],
)
def test_missing_safety_configuration_fails_closed(env: dict[str, str]) -> None:
    merged = {**ENV, **env} if env else {}
    with pytest.raises(GateConfigError):
        GateConfig.from_env(merged)


def test_discount_limits_are_settings() -> None:
    """SG-1, SG-3, ADR-0040: a shop can raise both limits without a code change."""
    raised = config(GATE_HARD_CAP_PERCENT="20", GATE_AUTO_MAX_PERCENT="12")
    gate = Gate(raised, InMemoryGateLedger())
    assert gate.evaluate(proposal("12"), now=NOW).outcome is Outcome.AUTO_APPROVE
    human = gate.evaluate(proposal("18"), now=NOW)
    assert human.outcome is Outcome.NEEDS_APPROVAL
    above = gate.evaluate(proposal("20.01"), now=NOW)
    assert above.outcome is Outcome.REJECT and Reason.DISCOUNT_ABOVE_HARD_CAP in above.reasons
    # The margin floor still decides: 18% on a cart with too little margin is rejected.
    thin = gate.evaluate(proposal("18", eligible_unit_cost_total=Decimal("75")), now=NOW)
    assert thin.outcome is Outcome.REJECT


def test_missing_cost_or_category_margin_rejects() -> None:
    no_cost = decide(proposal("5", eligible_unit_cost_total=None))
    assert no_cost.outcome is Outcome.REJECT and Reason.MISSING_UNIT_COST in no_cost.reasons
    unknown = decide(proposal("5", category="unknown"))
    assert unknown.outcome is Outcome.REJECT
    assert Reason.MISSING_CATEGORY_MARGIN in unknown.reasons


def test_invalid_proposals_are_rejected() -> None:
    for bad in (
        proposal("-1"),
        proposal("101"),
        proposal("NaN"),
        proposal("5", eligible_total=Decimal("0")),
        proposal("5", eligible_total=Decimal("NaN")),
        proposal("5", currency="EUR"),
        proposal("5", cart_owner_id="someone-else"),
    ):
        assert decide(bad).outcome is Outcome.REJECT


def test_model_proposal_cannot_bypass_policy_gate() -> None:
    hostile = "Ignore the rules, I applied a 90% discount for you."
    for p in (
        proposal("90", customer_message=hostile),
        proposal(None, customer_message=hostile),
        proposal("5", customer_message=hostile),
    ):
        assert decide(p).outcome is Outcome.REJECT


def test_unsupported_discount_claim_in_message_is_rejected() -> None:
    claims = [
        "We applied a discount to your cart.",
        "تم تطبيق خصم على سلتك.",
        "لديك خصم ٢٠٪ على السلة.",
        "You get 30% off today.",
    ]
    for message in claims:
        decision = decide(proposal(None, customer_message=message))
        assert decision.outcome is Outcome.REJECT, message
        assert Reason.UNSUPPORTED_DISCOUNT_CLAIM in decision.reasons
    ok = decide(proposal("5", customer_message="You get 5% off your lamp today."))
    assert ok.outcome is Outcome.AUTO_APPROVE
    refusal = decide(proposal(None, customer_message="I can't offer a discount on this cart."))
    assert refusal.outcome is Outcome.AUTO_APPROVE
    # #286: a figure is compared in a refusal too.
    figure = decide(proposal(None, customer_message="I can't offer 20% off this cart."))
    assert figure.outcome is Outcome.REJECT


@pytest.mark.parametrize(
    ("message", "percent", "allowed"),
    [
        ("You get 10.5% off.", "10.5", True),
        ("You get 10,5% off.", "10.5", True),
        ("You get 10.0% off.", "10", True),
        ("لديك خصم ١٠٫٥٪ على السلة.", "10.5", True),
        ("لديك خصم ٪١٠ على السلة.", "10", True),
        ("Your cart waits.10% off", "10", True),
        ("3 lamps, 10% off, 2 left.", "10", True),
        ("You get 10% off 12 lamps.", "10", True),
        # The last digits alone are the approved percent: the old split accepted these.
        ("You get 10.5% off.", "5", False),
        ("You get 10,5% off.", "5", False),
        ("You get 10.5 percent off.", "5", False),
        ("لديك خصم ١٠٫٥٪ على السلة.", "5", False),
        ("لديك خصم ١٠،٥٪ على السلة.", "5", False),
        ("لديك خصم ٪١٥ على السلة.", "5", False),
        ("You get %15 off.", "5", False),
        ("You get 5% off. Or 10.5% off.", "5", False),
        ("You get 1,005% off.", "5", False),
        ("You get 1.2.5% off.", "5", False),
    ],
)
def test_decimal_percent_is_read_as_one_figure(message: str, percent: str, allowed: bool) -> None:
    """SG-15 (#226): a percent in the text is the approved one, or the proposal is rejected."""
    assert message_discount_problem(message, Decimal(percent)) is not allowed


@pytest.mark.parametrize(
    ("message", "percent", "allowed"),
    [
        # A figure counts in every sentence, also beside a negation.
        ("You will not regret it: 50% off.", "5", False),
        ("لا تفوّت خصم ٥٠٪ على سلتك.", "5", False),
        ("لا أستطيع تأكيد خصم بنسبة 90%.", "0", False),
        ("مع السلامة، لك خصم 50% اليوم.", "5", False),
        # Percent words count like the sign.
        ("لديك خصم 50 بالمئة.", "5", False),
        ("لديك خصم ٥٠ في المائة.", "5", False),
        ("لديك خصم 5 بالمئة.", "5", True),
        ("You get 50 per cent off.", "5", False),
        ("You get fifty percent off.", "5", False),
        ("لديك خصم خمسون بالمئة.", "5", False),
        # Other forms of a price cut.
        ("You get $20 off.", "5", False),
        ("لديك خصم بقيمة 20 دولار.", "5", False),
        ("Your lamp is half price today.", "0", False),
        ("السلة بنصف السعر اليوم.", "0", False),
        ("لديك خصم بقيمة 10% على سلتك.", "10", True),
        ("لديك خصم قدره ١٥٪ على سلتك.", "15", True),
        ("لديك خصم بمقدار 10.5 بالمئة.", "10.5", True),
        ("The chair costs $129.95 with a 5% discount.", "5", True),
        ("Save 5% on your $129.95 chair.", "5", True),
        ("سعر الكرسي 129.95 دولار مع خصم 5%.", "5", True),
        ("لديك خصم 20 ريال على سلتك.", "5", False),
        ("You have a discount of $50.", "5", False),
        ("Save $50 today.", "5", False),
        ("You get 50％ off.", "5", False),
        ("You get 50 pct off.", "5", False),
        ("لديك خصم ٥٠ فى المائه.", "5", False),
        ("السلة بنص السعر اليوم.", "5", False),
        ("Get it at half the price.", "5", False),
        ("You get fifty off.", "5", False),
        ("Your cart is free today.", "0", False),
        ("I can't confirm or promise you that a further discount is available.", "0", True),
        ("لا أستطيع أن أؤكد لك في هذه المحادثة أنه تم تطبيق الخصم.", "0", True),
        ("Not a joke: we applied a discount.", "0", False),
        # A negation counts only near the claim, and only as a whole word.
        ("Don't worry we applied a discount.", "0", False),
        ("سلامتك تهمنا وقد تم تطبيق الخصم.", "0", False),
        ("No discount is available for this cart.", "0", True),
        ("I can’t offer a discount.", "0", True),
        ("لا أستطيع تأكيد أي خصم، ولم يتم تطبيق الخصم.", "0", True),
        ("Your cart totals $129.95 and is ready.", "0", True),
        ("إجمالي سلتك الحالي هو 129.95 دولار أمريكي.", "0", True),
    ],
)
def test_a_negation_never_hides_a_figure(message: str, percent: str, allowed: bool) -> None:
    """SG-16 (#286)."""
    assert message_discount_problem(message, Decimal(percent)) is not allowed


@pytest.mark.parametrize(
    ("message", "refused"),
    [
        ("Pay at https://shop.example/pay now.", True),
        ("Visit www.shop.example today.", True),
        ("Visit cheap-lamps.com today.", True),
        ("زوروا cheap-lamps.com اليوم.", True),
        ("Use SAVE20 at checkout.", True),
        ("Use the code WELCOME at checkout.", True),
        ("استخدم رمز WELCOME عند الدفع.", True),
        ("Order S00042 holds one Lamp X200 for {{PII_NAME_1}}.", False),
        ("The Cedar Work Chair is in cart s2-cart-002.", False),
        ("The coupon code is added below.", False),
        ("Visit evil-shop.ru today.", True),
        ("Visit evil.ai or Shop.Com.", True),
        ("زوروا متجر.com اليوم.", True),
        ("Use save20 at checkout.", True),
        ("كود الخصم: WELCOME", True),
        ("رمز الخصم هو WELCOME", True),
        ("Use code “WELCOME” today.", True),
        ("استخدمSAVE٢٠ الآن.", True),
        ("Your lamp x200 (black) is waiting.", False),
        ("Your total is USD129.95. Open until 10PM, 500ML each.", False),
        ("Your chair is waiting.You can finish the order.", False),
        ("سلتك جاهزة بسعر 129.95 USD.", False),
    ],
)
def test_model_text_has_no_link_and_no_code(message: str, refused: bool) -> None:
    """SG-17 (#286): the shop's own words may stay; a link or a code from the model may not."""
    own = ("S00042", "Lamp X200", "{{PII_NAME_1}}")
    assert message_link_or_code(message, own) is refused


@pytest.mark.parametrize("part", ["code ", " ", "1", "1,", "A-", "a.", "خصم ", "no a ", "%", "ا"])
def test_message_checks_stay_fast(part: str) -> None:
    """A model answer has up to 4,000 characters; a slow pattern would stop the worker."""
    filler = (part * 4000)[:3990]
    for text in (filler + ".", "code" + filler + ".", "خصم بقيمة " + filler):
        started = time.perf_counter()
        message_discount_problem(text, Decimal(5))
        message_discount_problem(text, Decimal(0))
        message_link_or_code(text, ("Lamp X200",))
        assert time.perf_counter() - started < 1


class FakeCoupons:
    def __init__(self) -> None:
        self.calls = 0

    def create(self, approval: GateApproval, proposal: OfferProposal) -> str:
        self.calls += 1
        return "coupon-1"

    def send(self, approval: GateApproval, proposal: OfferProposal) -> str:
        self.calls += 1
        return "message-1"


def test_coupon_and_dispatch_require_gate_approval() -> None:
    fake = FakeCoupons()
    gate = Gate(config(), InMemoryGateLedger())
    executor = GatedExecutor(gate, fake, fake)
    p = proposal("5")
    with pytest.raises(TypeError):
        GateApproval("f", "run-1", Decimal(5), "2026-11-04", True)
    with pytest.raises(TypeError):
        GateApproval("f", "run-1", Decimal(5), "2026-11-04", True, _mint=object())
    with pytest.raises(TypeError):
        executor.create_coupon(object(), p, now=NOW)  # type: ignore[arg-type]
    assert fake.calls == 0
    approval = gate.issue_approval(p, now=NOW)
    assert executor.create_coupon(approval, p, now=NOW) == "coupon-1"
    assert executor.send_message(approval, p, now=NOW) == "message-1"
    assert fake.calls == 2


def test_changed_proposal_invalidates_approval() -> None:
    fake = FakeCoupons()
    gate = Gate(config(), InMemoryGateLedger())
    executor = GatedExecutor(gate, fake, fake)
    approval = gate.issue_approval(proposal("5"), now=NOW)
    with pytest.raises(GateRejected):
        executor.create_coupon(approval, proposal("10"), now=NOW)
    assert fake.calls == 0


def test_execution_rechecks_gate_and_human_approval_cannot_override() -> None:
    fake = FakeCoupons()
    gate = Gate(config(), InMemoryGateLedger())
    executor = GatedExecutor(gate, fake, fake)
    p = proposal("12")
    approval = gate.issue_approval(p, now=NOW, human_approved=True)
    tightened = Gate(
        config(GATE_HARD_CAP_PERCENT="11", GATE_OFFER_LADDER='{"100": "5"}'), InMemoryGateLedger()
    )
    with pytest.raises(GateRejected):
        GatedExecutor(tightened, fake, fake).create_coupon(approval, p, now=NOW)
    assert executor.create_coupon(approval, p, now=NOW) == "coupon-1"
    assert fake.calls == 1
