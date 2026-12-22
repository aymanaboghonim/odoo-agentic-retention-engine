from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Policy decisions are documented in docs/adr/0018-financial-safety-gate-decisions.md.
# ADR-0040 (#241): both limits are business settings; these are only the defaults.
DEFAULT_HARD_CAP_PERCENT = Decimal("15")
DEFAULT_AUTO_MAX_PERCENT = Decimal("10")
CENT = Decimal("0.01")


class GateConfigError(Exception):
    """Safety configuration is missing or invalid; the gate must not authorize anything."""


class GateRejected(Exception):
    def __init__(self, reasons: tuple[Reason, ...]) -> None:
        super().__init__(", ".join(reason.value for reason in reasons))
        self.reasons = reasons


class Outcome(StrEnum):
    REJECT = "reject"
    NEEDS_APPROVAL = "needs_approval"
    AUTO_APPROVE = "auto_approve"


class Reason(StrEnum):
    INVALID_PROPOSAL = "invalid_proposal"
    CURRENCY_MISMATCH = "currency_mismatch"
    CART_OWNER_MISMATCH = "cart_owner_mismatch"
    DISCOUNT_ABOVE_HARD_CAP = "discount_above_hard_cap"
    UNSUPPORTED_DISCOUNT_CLAIM = "unsupported_discount_claim"
    MISSING_UNIT_COST = "missing_unit_cost"
    MISSING_CATEGORY_MARGIN = "missing_category_margin"
    MARGIN_BELOW_MINIMUM = "margin_below_minimum"
    COUPON_LIMIT_REACHED = "coupon_limit_reached"
    DAILY_BUDGET_EXHAUSTED = "daily_budget_exhausted"
    HUMAN_APPROVAL_REQUIRED = "human_approval_required"
    BULK_CAMPAIGN = "bulk_campaign"
    DISCOUNT_IN_APPROVAL_BAND = "discount_in_approval_band"
    STALE_AUTHORIZATION = "stale_authorization"
    DISCOUNT_NOT_LADDER = "discount_not_ladder"  # #177, ADR-0035


@dataclass(frozen=True)
class LadderStep:
    """#177, ADR-0035: from this eligible total on, offer this percent."""

    minimum_total: Decimal
    percent: Decimal


@dataclass(frozen=True)
class GateConfig:
    timezone: ZoneInfo
    currency: str
    daily_budget: Decimal
    category_min_margin: Mapping[str, Decimal]
    auto_max_percent: Decimal = DEFAULT_AUTO_MAX_PERCENT
    hard_cap_percent: Decimal = DEFAULT_HARD_CAP_PERCENT
    # #177: steps in ascending order. `from_env` always sets it (required); None exists only
    # for configs built in code by older tests and means "no ladder": no offer, no check.
    offer_ladder: tuple[LadderStep, ...] | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> GateConfig:
        """Build the config or raise GateConfigError. Nothing has a default except thresholds."""

        def required(key: str) -> str:
            value = env.get(key, "").strip()
            if not value:
                raise GateConfigError(f"{key} must be set.")
            return value

        try:
            timezone = ZoneInfo(required("GATE_TIMEZONE"))
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise GateConfigError("GATE_TIMEZONE must be a valid IANA timezone name.") from error
        budget = _decimal(required("GATE_DAILY_BUDGET"), "GATE_DAILY_BUDGET")
        if budget < 0:
            raise GateConfigError("GATE_DAILY_BUDGET must not be negative.")
        try:
            raw_margins = json.loads(required("GATE_CATEGORY_MIN_MARGINS"))
        except json.JSONDecodeError as error:
            raise GateConfigError("GATE_CATEGORY_MIN_MARGINS must be JSON.") from error
        if not isinstance(raw_margins, dict) or not raw_margins:
            raise GateConfigError("GATE_CATEGORY_MIN_MARGINS must be a non-empty JSON object.")
        margins: dict[str, Decimal] = {}
        for category, value in raw_margins.items():
            margin = _decimal(str(value), f"margin for {category}")
            if not Decimal(0) <= margin < Decimal(1):
                raise GateConfigError(f"Margin for {category} must be at least 0 and below 1.")
            margins[str(category)] = margin
        auto_max = _decimal(
            env.get("GATE_AUTO_MAX_PERCENT", str(DEFAULT_AUTO_MAX_PERCENT)), "GATE_AUTO_MAX_PERCENT"
        )
        hard_cap = _decimal(
            env.get("GATE_HARD_CAP_PERCENT", str(DEFAULT_HARD_CAP_PERCENT)), "GATE_HARD_CAP_PERCENT"
        )
        # ADR-0040: no ceiling in code. The margin floor, the budget and approval still apply.
        if not Decimal(0) <= auto_max <= hard_cap < Decimal(100):
            raise GateConfigError("Thresholds must satisfy 0 <= auto <= hard cap < 100.")
        return cls(
            timezone=timezone,
            currency=required("GATE_CURRENCY").upper(),
            daily_budget=budget,
            category_min_margin=margins,
            auto_max_percent=auto_max,
            hard_cap_percent=hard_cap,
            offer_ladder=parse_ladder(required(LADDER_KEY), hard_cap),
        )

    def day_for(self, moment: datetime) -> str:
        if moment.tzinfo is None:
            raise GateConfigError("Gate time must be timezone-aware.")
        return moment.astimezone(self.timezone).date().isoformat()


LADDER_KEY = "GATE_OFFER_LADDER"


def parse_ladder(raw: str, hard_cap: Decimal) -> tuple[LadderStep, ...]:
    """`{"100": "5", "250": "10"}`: thresholds and percents, fail closed (#177, ADR-0035).

    `{}` means no offers. Thresholds must be positive and distinct; percents must rise with
    the threshold, be above 0, and be at most the hard cap (a step above the auto-approve
    limit is allowed: the gate sends it to a human).
    """
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as error:
        raise GateConfigError(f"{LADDER_KEY} must be JSON.") from error
    if not isinstance(data, dict):
        raise GateConfigError(f"{LADDER_KEY} must be a JSON object of threshold: percent.")
    steps: list[LadderStep] = []
    for threshold, percent in data.items():
        minimum = _decimal(str(threshold), f"{LADDER_KEY} threshold")
        value = _decimal(str(percent), f"{LADDER_KEY} percent")
        if minimum <= 0:
            raise GateConfigError(f"{LADDER_KEY} thresholds must be above 0.")
        if not Decimal(0) < value <= hard_cap:
            raise GateConfigError(
                f"{LADDER_KEY} percents must be above 0 and at most the hard cap."
            )
        steps.append(LadderStep(minimum, value))
    steps.sort(key=lambda step: step.minimum_total)
    for lower, upper in zip(steps, steps[1:], strict=False):
        if lower.minimum_total == upper.minimum_total or lower.percent >= upper.percent:
            raise GateConfigError(f"{LADDER_KEY} thresholds must differ and percents must rise.")
    return tuple(steps)


def margin_after(total: Decimal, cost: Decimal, percent: Decimal) -> Decimal | None:
    """The gate's margin formula: (price after discount - cost) / price after discount."""
    price_after = total * (Decimal(100) - percent) / Decimal(100)
    if price_after <= 0:
        return None
    return (price_after - cost) / price_after


def ladder_percent(
    config: GateConfig, total: Decimal, cost: Decimal | None, category: str
) -> Decimal:
    """#177, ADR-0035: the offer for a single-category cart; 0 when no step fits.

    The highest step reached by the total, lowered one step at a time until the margin is
    above the category floor. No ladder, no floor for the category, or no valid unit cost: 0.
    """
    if not config.offer_ladder or not _finite(total) or total <= 0:
        return Decimal(0)
    minimum = config.category_min_margin.get(category)
    if minimum is None or cost is None or not _finite(cost) or cost < 0:
        return Decimal(0)
    reached = [step for step in config.offer_ladder if total >= step.minimum_total]
    for step in reversed(reached):
        margin = margin_after(total, cost, step.percent)
        if margin is not None and margin > minimum:
            return step.percent
    return Decimal(0)


def _decimal(raw: str, label: str) -> Decimal:
    try:
        value = Decimal(raw.strip())
    except InvalidOperation as error:
        raise GateConfigError(f"{label} must be a number.") from error
    if not value.is_finite():
        raise GateConfigError(f"{label} must be finite.")
    return value


@dataclass(frozen=True)
class OfferProposal:
    run_id: str
    customer_id: str
    cart_id: str
    cart_owner_id: str
    category: str
    currency: str
    eligible_total: Decimal
    eligible_unit_cost_total: Decimal | None
    proposed_discount_percent: Decimal | None
    is_bulk: bool = False
    customer_message: str | None = None
    language: Literal["en", "ar"] = "en"
    # #227: the last valid day of the coupon; the message states it and Odoo stores it.
    coupon_expires: date | None = None

    def fingerprint(self) -> str:
        canonical = json.dumps(asdict(self), default=str, sort_keys=True, ensure_ascii=True)
        return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class GateDecision:
    outcome: Outcome
    reasons: tuple[Reason, ...]
    fingerprint: str
    discount_amount: Decimal
    margin: Decimal | None


class LedgerPeek(Protocol):
    def check(
        self, *, day: str, customer_id: str, cart_id: str, run_id: str, amount: Decimal
    ) -> Reason | None: ...


# ---------------------------------------------------------------- the customer message
# Text checks (SG-10, SG-15 to SG-17, AP-13). They are a second check: the money is limited by
# the structured discount, the ladder and the coupon. They look for the known forms, so a pass
# does not prove that a text is right. Every pattern must stay fast on 4,000 characters: a
# repeated part never stands next to another one that can match the same characters.

_CHARACTERS = str.maketrans(
    {
        **dict(zip("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789", strict=True)),
        "٪": "%",
        "٫": ".",
        "。": ".",
        "ى": "ي",
        "’": "'",
        "‘": "'",
        **dict.fromkeys("“”„«»", '"'),
        **dict.fromkeys("–—", "-"),
        # Characters that a reader does not see: joiners, direction marks, tatweel, soft hyphen.
        **dict.fromkeys("\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\u061c\u00ad\u0640"),
    }
)


def _normal(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(_CHARACTERS)


# ---------------------------------------------------------------- discounts

# #226: one figure with its separators ("10.5%", "10,5%", "١٠٫٥٪"). `++` never gives a digit back,
# so "10%" is never read as "1", and a figure starts only at its first digit.
_FIGURE = r"(?<!\d)(?<!\d[.,،٬])\d++(?:[.,،٬]\d++)*+"
_PERCENT_WORD = r"(?:percent(?:age)?\b|per\s++cent\b|pct\b|(?:بال|في\s++ال)(?:مئ|مائ|مي)[ةه](?!\w))"
# The sign may also come first, as in Arabic text ("٪١٥"), but not after another figure.
_PERCENT = re.compile(
    rf"({_FIGURE})\s*+(?:%|{_PERCENT_WORD})|(?<!\d)(?<!\d\s)%\s?({_FIGURE})", re.IGNORECASE
)
# A percent without a readable figure ("fifty percent") cannot be compared, so it is refused.
_PERCENT_MARK = re.compile(rf"%|{_PERCENT_WORD}", re.IGNORECASE)
_DECIMAL_FIGURE = re.compile(r"\d+(?:[.,،]\d{1,2})?")
_CURRENCY = (
    r"(?:[$€£]|\b(?:usd|sar|eur|gbp|aed|egp|dollars?|euros?|riyals?|pounds?)\b|"
    r"(?:دولار|ريال|يورو|جنيه|درهم|دينار)\w{0,3}+)"
)
_MONEY = rf"(?:{_CURRENCY}\s*+{_FIGURE}|{_FIGURE}\s*+{_CURRENCY})"
# An amount of money as the discount; the offer is always a percent. A price next to the offer
# ("$129.95 with a 5% discount") stays allowed, so the discount word must touch the amount.
_AMOUNT_OFF = re.compile(
    rf"{_MONEY}\s++(?:off|discount)\b|"
    rf"\b(?:save|discount\s++of|off)\s++{_MONEY}|"
    rf"\b(?:خصم|خصما|خصمًا|توفير|وفر)\s++(?:(?:بقيمة|قدره|بمقدار|بمبلغ)\s++)?{_MONEY}|"
    rf"خصم\w{{0,2}}+\s++(?:بقيمة|قدره|بمقدار|بمبلغ)\s++{_FIGURE}(?!\s*+(?:%|{_PERCENT_WORD}))",
    re.IGNORECASE,
)
# A separator between two digits belongs to a figure; anywhere else it ends a clause.
_CLAUSE_END = re.compile(
    r"(?<!\d)[.,،]+|[.,،]+(?!\d)|[!?؟;\n]+|:(?!\d)|\s-+\s|"
    r"\b(?:but|however|although|and)\b|\b(?:ولكن|لكن|بس)\b"
)
# Any other price cut: never right, because the system states the offer as a percent.
_OTHER_CUTS = (
    re.compile(r"\bhalf(?:[\s-]++the)?[\s-]++(?:off|price)\b", re.IGNORECASE),
    re.compile(r"\b(?:ten|(?:twen|thir|for|fif|six|seven|eigh|nine)ty)\s++off\b", re.IGNORECASE),
    re.compile(r"\bget\s++one\s++free\b|\b(?:cart|order)\s++is\s++free\b", re.IGNORECASE),
    re.compile(r"\bب?(?:نصف|نص)\s++(?:السعر|الثمن)|\b(?:سلتك|طلبك)\s++مجان"),
)
# A claim that some discount exists, without a figure: wrong only when there is no offer.
_CLAIMS = (
    re.compile(
        r"\b(?:apply|applied|offer|offering|grant|granted|give|gave|provide|provided|"
        r"add|added|activate|activated|approve|approved)\b.{0,40}\b"
        r"(?:discount|coupon|promo(?:tion)?|offer|deal)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:discount|coupon|promo(?:tion)?|offer|deal)\b.{0,40}\b"
        r"(?:applied|active|available|added|approved|granted)\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?:تم|جري)\s++(?:تطبيق|إضافة|تفعيل|اعتماد).{0,40}(?:خصم|عرض|قسيمة|كوبون)"),
    re.compile(r"(?:أمنحك|أعطيك|سأطبق|طبقنا|أضفنا|استفد من).{0,40}(?:خصم|عرض|قسيمة|كوبون)"),
)
# Whole words only: the short Arabic words also appear inside other words ("سلامة").
_NEGATION = re.compile(
    r"\b(?:not|never|cannot|can't|won't|wouldn't|isn't|aren't|don't|doesn't|"
    r"unable|unavailable|unverified|unconfirmed)\b(?!\s(?:worry|miss|forget|wait|hesitate|only)\b)|"
    r"\bno\s(?:\w{1,20}+\s){0,2}(?:discount|coupon|promo(?:tion)?|offer|deal)s?\b|"
    r"\b[وف]?(?:لا|لن|لم|ليس|ليست|غير|مش|مو|ما\s?(?:أقدر|يمكن|أستطيع))\b",
    re.IGNORECASE,
)
_NEGATION_REACH = 60  # characters before the claim, in the same clause


def _claimed(clause: str, patterns: Iterable[re.Pattern[str]]) -> bool:
    for pattern in patterns:
        for claim in pattern.finditer(clause):
            near = clause[max(0, claim.start() - _NEGATION_REACH) : claim.end()]
            if not _NEGATION.search(near):
                return True
    return False


def message_discount_problem(message: str | None, proposed: Decimal) -> bool:
    """True if the text claims a discount that the structured field does not.

    A figure is compared in every sentence, also in a refusal: a negation next to a figure
    does not prove that the figure is refused. Only a claim without a figure may be negated.
    """
    if not message:
        return False
    text = _normal(message).casefold()
    for match in _PERCENT.finditer(text):
        figure = match.group(1) or match.group(2)
        # An ambiguous figure ("1,000%", "3,10,5%") is never read as the approved one.
        if not _DECIMAL_FIGURE.fullmatch(figure):
            return True
        if Decimal(re.sub("[,،]", ".", figure)) != proposed:
            return True
    if _PERCENT_MARK.search(_PERCENT.sub(" ", text)) or _AMOUNT_OFF.search(text):
        return True
    patterns = _OTHER_CUTS if proposed > 0 else (*_OTHER_CUTS, *_CLAIMS)
    return any(_claimed(clause, patterns) for clause in _CLAUSE_END.split(text))


# ---------------------------------------------------------------- links and codes

# The system adds the coupon code (`with_coupon_line`); a link or a code from the model is
# invented. "waiting.You" is a missing space, so a last part like "You" is not an address
# unless it is a common one.
_LINK = re.compile(
    r"https?:|://|\bwww\.|"
    r"[\w-]\.(?:[a-z]{2,}+|[A-Z]{2,}+)(?![A-Za-z])|"
    r"[\w-]\.(?i:com|net|org|shop|store|info|site|online|link|app)(?![A-Za-z])|"
    r"[\w-]\.(?:السعودية|مصر|امارات|شبكة|موقع)\b|"
    r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])",
)
_TOKEN = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{4,}+")
_UPPER_CODE = re.compile(r"(?=[^A-Z]*[A-Z])(?=[^0-9]*[0-9])[A-Z0-9_-]+")
_WORD_CODE = re.compile(r"[A-Za-z]{3,}[0-9]{1,4}")  # "save20"
# A price, a time or a size: "USD129", "10AM", "500ML"; "50OFF" is not one.
_MEASURE = re.compile(r"(?:USD|SAR|EUR|GBP|AED|EGP)[0-9]+|[0-9]+(?!OFF)[A-Z]{1,3}", re.IGNORECASE)
_NAMED_CODE = re.compile(
    r"(?:\b(?i:code|coupon|voucher)|رمز|كود|كوبون|قسيمة)(?:\s++الخصم)?(?:\s++(?i:is|هو))?"
    r"(?:\s*+[:\"'])?+\s*+[\"']?[A-Z][A-Z0-9_-]{3,}+(?![a-z])"
)


def message_link_or_code(message: str, allowed: Iterable[str] = ()) -> bool:
    """True if the text holds a link, a web address or a code.

    `allowed` is text that the system gave the model: product names, order references and PII
    tokens. Each of their words may stay too, because a message often shortens a product name.
    """
    text = _normal(message)
    names = sorted((_normal(name) for name in allowed if name), key=len, reverse=True)
    for name in names:
        text = text.replace(name, "x")
    words = {word.casefold() for name in names for word in _TOKEN.findall(name)}
    if _LINK.search(text) or _NAMED_CODE.search(text):
        return True
    return any(
        (_UPPER_CODE.fullmatch(token) or _WORD_CODE.fullmatch(token))
        and token.casefold() not in words
        and not _MEASURE.fullmatch(token)
        for token in _TOKEN.findall(text)
    )


# ---------------------------------------------------------------- amounts and the gate


def discount_amount(eligible_total: Decimal, percent: Decimal) -> Decimal:
    return (eligible_total * percent / Decimal(100)).quantize(CENT, rounding=ROUND_HALF_UP)


def _finite(value: Decimal | None) -> bool:
    return value is not None and value.is_finite()


def evaluate(
    proposal: OfferProposal,
    config: GateConfig,
    *,
    now: datetime,
    ledger: LedgerPeek | None = None,
) -> GateDecision:
    reasons: list[Reason] = []
    percent = proposal.proposed_discount_percent
    if percent is None:
        percent = Decimal(0)

    total = proposal.eligible_total
    valid = (
        _finite(total)
        and total > 0
        and percent.is_finite()
        and Decimal(0) <= percent <= Decimal(100)
        and bool(proposal.run_id and proposal.customer_id and proposal.cart_id)
    )
    if not valid:
        return GateDecision(
            Outcome.REJECT, (Reason.INVALID_PROPOSAL,), proposal.fingerprint(), Decimal(0), None
        )

    if proposal.currency.upper() != config.currency:
        reasons.append(Reason.CURRENCY_MISMATCH)
    if proposal.cart_owner_id != proposal.customer_id:
        reasons.append(Reason.CART_OWNER_MISMATCH)
    if percent > config.hard_cap_percent:
        reasons.append(Reason.DISCOUNT_ABOVE_HARD_CAP)
    if message_discount_problem(proposal.customer_message, percent):
        reasons.append(Reason.UNSUPPORTED_DISCOUNT_CLAIM)
    # #177, ADR-0035: a non-zero discount must be the ladder's value for this cart, whatever
    # built the proposal. A 0% reminder moves no money and is always allowed.
    if (
        config.offer_ladder is not None
        and percent > 0
        and percent
        != ladder_percent(config, total, proposal.eligible_unit_cost_total, proposal.category)
    ):
        reasons.append(Reason.DISCOUNT_NOT_LADDER)

    margin: Decimal | None = None
    amount = Decimal(0)
    if percent > 0 and percent <= config.hard_cap_percent:
        amount = discount_amount(total, percent)
        price_after = total * (Decimal(100) - percent) / Decimal(100)
        minimum = config.category_min_margin.get(proposal.category)
        cost = proposal.eligible_unit_cost_total
        if minimum is None:
            reasons.append(Reason.MISSING_CATEGORY_MARGIN)
        if not _finite(cost) or cost is None or cost < 0:
            reasons.append(Reason.MISSING_UNIT_COST)
        elif minimum is not None:
            margin = (price_after - cost) / price_after
            if margin <= minimum:
                reasons.append(Reason.MARGIN_BELOW_MINIMUM)
        if ledger is not None and not reasons:
            blocked = ledger.check(
                day=config.day_for(now),
                customer_id=proposal.customer_id,
                cart_id=proposal.cart_id,
                run_id=proposal.run_id,
                amount=amount,
            )
            if blocked is not None:
                reasons.append(blocked)

    if reasons:
        outcome = Outcome.REJECT
    elif proposal.is_bulk:
        outcome, reasons = Outcome.NEEDS_APPROVAL, [Reason.BULK_CAMPAIGN]
    elif percent > config.auto_max_percent:
        outcome, reasons = Outcome.NEEDS_APPROVAL, [Reason.DISCOUNT_IN_APPROVAL_BAND]
    else:
        outcome = Outcome.AUTO_APPROVE
    return GateDecision(outcome, tuple(reasons), proposal.fingerprint(), amount, margin)


_MINT = object()


@dataclass(frozen=True)
class GateApproval:
    """Proof that the gate approved one exact proposal. Only the Gate can create it."""

    fingerprint: str
    run_id: str
    discount_amount: Decimal
    day: str
    human_approved: bool
    _mint: object = field(repr=False, compare=False, default=None)

    def __post_init__(self) -> None:
        if self._mint is not _MINT:
            raise TypeError("GateApproval can only be created by the Gate.")


class Ledger(LedgerPeek, Protocol):
    def reserve(
        self,
        *,
        day: str,
        customer_id: str,
        cart_id: str,
        run_id: str,
        amount: Decimal,
        daily_budget: Decimal,
    ) -> Reason | None: ...


class Gate:
    def __init__(self, config: GateConfig, ledger: Ledger) -> None:
        self._config = config
        self._ledger = ledger

    def evaluate(self, proposal: OfferProposal, *, now: datetime) -> GateDecision:
        return evaluate(proposal, self._config, now=now, ledger=self._ledger)

    def offer_percent(self, total: Decimal, cost: Decimal | None, category: str) -> Decimal:
        """#177: the ladder's offer for a single-category cart (the gate checks the same)."""
        return ladder_percent(self._config, total, cost, category)

    def issue_approval(
        self, proposal: OfferProposal, *, now: datetime, human_approved: bool = False
    ) -> GateApproval:
        """Re-evaluate, require human approval when needed, and reserve budget atomically."""
        decision = self.evaluate(proposal, now=now)
        if decision.outcome is Outcome.REJECT:
            raise GateRejected(decision.reasons)
        if decision.outcome is Outcome.NEEDS_APPROVAL and not human_approved:
            raise GateRejected((Reason.HUMAN_APPROVAL_REQUIRED, *decision.reasons))
        day = self._config.day_for(now)
        if decision.discount_amount > 0:
            blocked = self._ledger.reserve(
                day=day,
                customer_id=proposal.customer_id,
                cart_id=proposal.cart_id,
                run_id=proposal.run_id,
                amount=decision.discount_amount,
                daily_budget=self._config.daily_budget,
            )
            if blocked is not None:
                raise GateRejected((blocked,))
        return GateApproval(
            fingerprint=decision.fingerprint,
            run_id=proposal.run_id,
            discount_amount=decision.discount_amount,
            day=day,
            human_approved=human_approved,
            _mint=_MINT,
        )

    def verify(self, approval: GateApproval, proposal: OfferProposal, *, now: datetime) -> None:
        """Run immediately before execution (AS-5); approval cannot waive a hard rejection."""
        if not isinstance(approval, GateApproval):
            raise TypeError("A GateApproval is required.")
        if approval.fingerprint != proposal.fingerprint():
            raise GateRejected((Reason.HUMAN_APPROVAL_REQUIRED,))
        if approval.day != self._config.day_for(now):
            raise GateRejected((Reason.STALE_AUTHORIZATION,))
        decision = evaluate(proposal, self._config, now=now)
        if decision.outcome is Outcome.REJECT:
            raise GateRejected(decision.reasons)
        if decision.outcome is Outcome.NEEDS_APPROVAL and not approval.human_approved:
            raise GateRejected((Reason.HUMAN_APPROVAL_REQUIRED,))


def as_dict(decision: GateDecision) -> dict[str, Any]:
    return {
        "outcome": decision.outcome.value,
        "reasons": [reason.value for reason in decision.reasons],
        "fingerprint": decision.fingerprint,
        "discount_amount": str(decision.discount_amount),
        "margin": None if decision.margin is None else str(decision.margin),
    }
