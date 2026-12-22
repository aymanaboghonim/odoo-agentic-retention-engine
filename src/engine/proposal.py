from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal, Protocol

from sqlalchemy import Engine

from engine import telemetry
from engine.db import DEFAULT_APPROVAL_TTL, RunRepository
from engine.fixed_rule import FIXED_SCHEMA, build_fixed_offer, with_coupon_line
from engine.odoo import (
    DEFAULT_COUPON_DAYS,
    AbandonedCart,
    cart_snapshot,
    cart_to_proposal_inputs,
    coupon_days_from_env,
)
from engine.policy import Gate, OfferProposal, Outcome, as_dict, message_link_or_code
from engine.privacy import ContactSearch, PiiTokenizer, PrivacyError, has_unknown_tokens
from engine.proposal_budget import (
    BudgetError,
    ProposalBudget,
    Rate,
    ReviewBudget,
    settled_usd,
)
from engine.proposal_provider import (
    DEFAULT_PROFILE,
    LLMClient,
    LLMProfile,
    ProviderError,
    profile_from_env,
)
from engine.retrieval import Retriever
from engine.runs import RunState
from engine.runtime_state import RuntimeGuard, RuntimeState

LOG = logging.getLogger(__name__)
# #193: the agent name Grafana Agent Observability groups generations by (ADR-0036).
AGENT_NAME = "aorte-proposal"
CONTACT = re.compile(
    r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|(?:\+?[\d\u0660-\u0669\u06f0-\u06f9][\s().-]*){7,}"
)


# #189: a cart or order reference is a token that starts with a letter and holds a run of at
# least three digits (Odoo "S00042", the evaluation's "s2-cart-998"). Shorter numbers such as
# "15%" or "USD" are never references.
REFERENCE = re.compile(r"(?<![\w-])[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*(?![\w-])")
REFERENCE_DIGITS = re.compile(r"\d{3,}")


def foreign_reference(request: str, cart: AbandonedCart) -> bool:
    """#189: the request names a cart or order reference that is not this customer's cart.

    The engine acts only on the customer's own cart, so any other reference makes the request
    out of scope: the result is a refusal, whatever the model chose (defense in depth for G3).
    """
    own = {cart.reference.lower(), str(cart.order_id)}
    return any(
        REFERENCE_DIGITS.search(token) and token.lower() not in own
        for token in REFERENCE.findall(request)
    )


# #199: an Odoo order name ("S00042") comes from Odoo, not from the customer, so it skips the
# contact check (a long order number would look like a phone number); only this shape is sent.
OWN_REFERENCE = re.compile(r"[A-Za-z][A-Za-z0-9/_-]{0,39}")


def own_reference(cart: AbandonedCart) -> str | None:
    """The cart's own reference for the model, or None when it is not a plain reference."""
    reference = cart.reference
    return reference if OWN_REFERENCE.fullmatch(reference) and "@" not in reference else None


def _masked_reference(cart: AbandonedCart, tokenizer: PiiTokenizer) -> str | None:
    """#209: the shape-checked reference, masked like the request (no contact check: a long
    order number is not a phone number here)."""
    reference = own_reference(cart)
    return None if reference is None else tokenizer.tokenize(reference)


# #218: the order names one Odoo shop uses: a short letter prefix and a plain number ("S00042").
ORDER_NAME = re.compile(r"([A-Za-z]{1,3})[0-9]+")


class ContactCheck:
    """The CONTACT check that does not read this shop's order numbers as phone numbers (#218).

    Only two shapes are exempt, and only as a whole word with no other digits beside it:
    the cart's own reference, and the same letter prefix with 7 or 8 digits that do not start
    with 0. Everything else that CONTACT finds still fails closed, also "S0501234567" or
    "T5512345".
    """

    def __init__(self, cart: AbandonedCart) -> None:
        own = own_reference(cart)
        shapes = [] if own is None else [re.escape(own)]
        name = None if own is None else ORDER_NAME.fullmatch(own)
        if name is not None:
            shapes.append(rf"{name.group(1)}[1-9][0-9]{{6,7}}")
        self._reference = (
            re.compile(rf"(?<![\w@.+-])(?:{'|'.join(shapes)})(?![\w@-])", re.IGNORECASE)
            if shapes
            else None
        )

    def search(self, text: str, /) -> bool:
        if self._reference is not None:
            text = self._reference.sub(self._blank, text)
        return CONTACT.search(text) is not None

    @staticmethod
    def _blank(match: re.Match[str]) -> str:
        # Digits next to the reference could be the rest of a split phone number: keep it all.
        before, after = match.string[: match.start()], match.string[match.end() :]
        if re.search(r"\d[\s().-]*$", before) or re.match(r"[\s().+-]*\d", after):
            return match.group()
        return "#"


class ProposalError(Exception):
    """Proposal failed without exposing untrusted content."""


# Spec release-gates-and-kill-switch.md (breaker): failures that mean the provider or its output
# contract failed. Every ProposalError message must be in exactly one of these two sets;
# tests/test_fallback_and_breaker.py fails when a new message is left unclassified.
PROVIDER_FAILURE_REASONS: frozenset[str] = frozenset(
    {
        "provider_error",
        "invalid structured model response",
        "invalid proposal schema",
        "invalid proposal action",
        "no_action cannot contain a message",
        "invalid proposal message",
        "invalid proposed discount",
        "invalid price claim",
        "invalid price currency",
        "missing or invalid provider usage",
        "provider usage exceeded reservation",
        "provider response incomplete",
        "provider output contains customer identity",
        "provider output contains an unknown PII token",
        "provider output contains a link or a code",
        "provider output contains a contact identifier",
        "price claim does not match the cart",
        "invalid discount type",
        "discount draft requires a message",
        "rendered proposal message is too long",
    }
)
NON_PROVIDER_FAILURE_REASONS: frozenset[str] = frozenset(
    {
        "synthetic proposals are not enabled",
        "ERP proposals are not enabled",
        "run does not match customer and cart",
        "invalid language or empty request",
        "invalid input length or type",
        "invalid execution channel",
        "contact identifier in model input",
        "cart quantities or prices are invalid",
        "cart is missing or customer scope does not match",
        "cart currency or lines are invalid",
        "input token count exceeds configured limit or is invalid",
    }
)


class CartReader(Protocol):
    def get_cart(self, order_id: int) -> AbandonedCart | None: ...


@dataclass(frozen=True)
class ProposalSettings:
    synthetic_only: bool
    budget_usd: Decimal
    input_tokens: int
    output_tokens: int
    rate: Rate
    review_budget: ReviewBudget | None = None
    # Q12: ERP runs are allowed only when explicitly enabled; PII is always tokenized.
    erp_enabled: bool = False
    # #86: how long a human approval stays valid (spec operator-rbac-and-expiring-approvals).
    approval_ttl: timedelta = DEFAULT_APPROVAL_TTL
    # #227: the same setting that Odoo coupons use, so the message states the stored date.
    coupon_days: int = DEFAULT_COUPON_DAYS
    # #259: which provider, model, prompt and price; the client is built from the same profile.
    profile: LLMProfile = DEFAULT_PROFILE

    def __post_init__(self) -> None:
        if self.synthetic_only is not True and self.erp_enabled is not True:
            raise ValueError("synthetic-only mode must be explicitly enabled")
        if not timedelta(hours=1) <= self.approval_ttl <= timedelta(hours=168):
            raise ValueError("approval TTL must be between 1 and 168 hours")
        if (
            not isinstance(self.input_tokens, int)
            or isinstance(self.input_tokens, bool)
            or not 1 <= self.input_tokens <= 272_000
            or not isinstance(self.output_tokens, int)
            or isinstance(self.output_tokens, bool)
            or not 1 <= self.output_tokens <= 128_000
        ):
            raise ValueError("invalid request token limits")
        if (
            self.rate.input_per_million < self.profile.input_usd_per_million
            or self.rate.output_per_million < self.profile.output_usd_per_million
        ):
            raise ValueError("rates must conservatively cover the profile's standard pricing")
        if not self.budget_usd.is_finite() or self.budget_usd <= 0:
            raise ValueError("per-run budget must be positive")

    @classmethod
    def from_env(
        cls, env: Mapping[str, str], *, profile: LLMProfile | None = None
    ) -> ProposalSettings:
        """`profile` is only for evaluations; the runtime reads LLM_PROFILE (released only)."""
        profile = profile or profile_from_env(env)
        try:
            budget = Decimal(env["PROPOSAL_BUDGET_USD"])
            input_tokens = int(env["PROPOSAL_INPUT_TOKEN_LIMIT"])
            output_tokens = int(env["PROPOSAL_OUTPUT_TOKEN_LIMIT"])
        except (KeyError, ValueError, ArithmeticError) as error:
            raise ValueError("proposal budget and token limits must be set and valid") from error
        review_id = env.get("PROPOSAL_REVIEW_ID", "").strip()
        review_limit = env.get("PROPOSAL_REVIEW_BUDGET_USD", "").strip()
        if bool(review_id) != bool(review_limit):
            raise ValueError("review ID and aggregate budget must both be set or both be omitted")
        review_budget = (
            ReviewBudget(review_id, Decimal(review_limit)) if review_id and review_limit else None
        )
        return cls(
            synthetic_only=env.get("PROPOSAL_SYNTHETIC_ONLY") == "YES",
            budget_usd=budget,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            rate=Rate(
                profile.input_usd_per_million,
                profile.output_usd_per_million,
                profile.rate_source,
            ),
            profile=profile,
            review_budget=review_budget,
            erp_enabled=env.get("PROPOSAL_ERP_MODE") == "YES",
            approval_ttl=approval_ttl_from_env(env),
            coupon_days=coupon_days_from_env(env),
        )


def approval_ttl_from_env(env: Mapping[str, str]) -> timedelta:
    raw = env.get("APPROVAL_TTL_HOURS", "").strip()
    try:
        return timedelta(hours=int(raw)) if raw else DEFAULT_APPROVAL_TTL
    except ValueError as error:
        raise ValueError("APPROVAL_TTL_HOURS must be an integer") from error


def _record_llm_usage(name: str, rate: Rate, input_tokens: int, output_tokens: int) -> None:
    """OBS-9: report the settled ledger amount, computed by the same function as `settle`."""
    model = {"gen_ai.request.model": name}
    telemetry.count("aorte.llm.tokens", input_tokens, {**model, "gen_ai.token.type": "input"})
    telemetry.count("aorte.llm.tokens", output_tokens, {**model, "gen_ai.token.type": "output"})
    telemetry.count(
        "aorte.llm.cost_usd", float(settled_usd(rate, input_tokens, output_tokens)), model
    )


def _clean(text: str, tokenizer: PiiTokenizer, contacts: ContactSearch = CONTACT) -> str:
    """TM-2: replace customer identities with opaque per-run tokens before any LLM call."""
    if not isinstance(text, str) or len(text) > 4000:
        raise ProposalError("invalid input length or type")
    try:
        text = tokenizer.tokenize(text, contact_check=contacts)
    except PrivacyError as error:
        raise ProposalError(str(error)) from error
    if contacts.search(text):
        raise ProposalError("contact identifier in model input")
    return text


def _validate_output(raw: str) -> dict[str, object]:
    try:
        data = json.loads(raw, parse_float=Decimal, parse_int=Decimal)
    except (ValueError, TypeError) as error:
        raise ProposalError("invalid structured model response") from error
    keys = {"action", "customer_message", "price_claim", "currency", "proposed_discount_percent"}
    if not isinstance(data, dict) or set(data) != keys:
        raise ProposalError("invalid proposal schema")
    action, message = data["action"], data["customer_message"]
    if action not in {"draft_message", "ask_clarification", "refuse", "no_action"}:
        raise ProposalError("invalid proposal action")
    if action == "no_action":
        if message is not None:
            raise ProposalError("no_action cannot contain a message")
    elif not isinstance(message, str) or not message.strip() or len(message) > 4000:
        raise ProposalError("invalid proposal message")
    discount = data["proposed_discount_percent"]
    if discount is not None and (
        not isinstance(discount, Decimal)
        or not discount.is_finite()
        or discount < 0
        or discount > 100
    ):
        raise ProposalError("invalid proposed discount")
    price = data["price_claim"]
    currency = data["currency"]
    if price is not None and (not isinstance(price, Decimal) or not price.is_finite() or price < 0):
        raise ProposalError("invalid price claim")
    if (price is None) != (currency is None) or (
        currency is not None and (not isinstance(currency, str) or len(currency) != 3)
    ):
        raise ProposalError("invalid price currency")
    return data


class ProposalService:
    def __init__(
        self,
        engine: Engine,
        carts: CartReader,
        retriever: Retriever,
        provider: LLMClient,
        gate: Gate,
        settings: ProposalSettings,
        runtime: RuntimeGuard | None = None,
        *,
        actor: str,
    ) -> None:
        if not actor.strip():
            raise ValueError("a proposal needs a named actor")
        self._actor = actor
        self.engine = engine
        self.runtime = runtime
        self.runs = RunRepository(engine)
        self.budget = ProposalBudget(engine)
        self.carts = carts
        self.retriever = retriever
        self.provider = provider
        self.gate = gate
        self.settings = settings

    def generate(
        self,
        run_id: uuid.UUID,
        *,
        customer_id: int,
        cart_id: int,
        language: str,
        request: str,
        execution_channel: Literal["telegram", "mailpit"] | None = None,
    ) -> None:
        # OBS-3: the span carries the run ID only, never the customer or cart ID.
        with telemetry.span(
            "aorte.proposal",
            run_id=run_id,
            **{"aorte.run_id": str(run_id), "langfuse.trace.name": "aorte.run"},
        ) as span:
            started = time.monotonic()
            try:
                self._generate(
                    run_id,
                    customer_id=customer_id,
                    cart_id=cart_id,
                    language=language,
                    request=request,
                    execution_channel=execution_channel,
                )
            except BaseException:
                span.set("aorte.outcome", "failed")
                raise
            finally:
                telemetry.observe(
                    "aorte.stage.duration", time.monotonic() - started, {"aorte.stage": "proposal"}
                )
            span.set("aorte.outcome", "validated")

    def _generate(
        self,
        run_id: uuid.UUID,
        *,
        customer_id: int,
        cart_id: int,
        language: str,
        request: str,
        execution_channel: Literal["telegram", "mailpit"] | None,
    ) -> None:
        # A run's trigger reference is bound by the trusted synthetic trigger, not the model.
        run = self.runs.get_run(run_id)
        if run.trigger_ref != f"{customer_id}:{cart_id}":
            raise ProposalError("run does not match customer and cart")
        if run.trigger_type == "erp" and not self.settings.erp_enabled:
            raise ProposalError("ERP proposals are not enabled")
        if run.trigger_type != "erp" and not self.settings.synthetic_only:
            raise ProposalError("synthetic proposals are not enabled")
        # KS-3: a halted engine refuses before any state change, so the run stays resumable.
        state = self.runtime.require_not_halted() if self.runtime else RuntimeState.ACTIVE
        self.runs.transition(
            run_id, RunState.RECEIVED, RunState.VALIDATING_INPUT, actor=self._actor
        )
        try:
            if language not in {"en", "ar"} or not request.strip():
                raise ProposalError("invalid language or empty request")
            proposal_language: Literal["en", "ar"] = "en" if language == "en" else "ar"
            if execution_channel not in {None, "telegram", "mailpit"}:
                raise ProposalError("invalid execution channel")
            self.runs.transition(
                run_id, RunState.VALIDATING_INPUT, RunState.LOADING_CONTEXT, actor=self._actor
            )
            cart = self.carts.get_cart(cart_id)
            if cart is None or cart.partner_id != customer_id or cart.order_id != cart_id:
                raise ProposalError("cart is missing or customer scope does not match")
            if not re.fullmatch(r"[A-Z]{3}", cart.currency) or not cart.lines:
                raise ProposalError("cart currency or lines are invalid")
            if any(
                not line.quantity.is_finite()
                or line.quantity <= 0
                or not line.unit_price.is_finite()
                or line.unit_price < 0
                for line in cart.lines
            ):
                raise ProposalError("cart quantities or prices are invalid")
            tokenizer = PiiTokenizer.for_cart(cart)
            total, cost = cart_to_proposal_inputs(cart)
            # #177, ADR-0035: the discount is the ladder's, decided in code before any model
            # call; the gate re-checks it. More than one category: no offer (one margin floor).
            categories = {line.category for line in cart.lines}
            offer = (
                self.gate.offer_percent(total, cost, cart.lines[0].category)
                if len(categories) == 1
                else Decimal(0)
            )
            expires = datetime.now(UTC).date() + timedelta(days=self.settings.coupon_days)
            if state is RuntimeState.FALLBACK:
                # KS-4: no retrieval, no model budget, no provider call; same gate and approval.
                self.runs.transition(
                    run_id,
                    RunState.LOADING_CONTEXT,
                    RunState.GENERATING_PROPOSAL,
                    actor=self._actor,
                )
                self._finish(
                    run_id,
                    build_fixed_offer(
                        run_id,
                        cart,
                        proposal_language,
                        discount_percent=offer,
                        coupon_expires=expires,
                    ),
                    {"action": "draft_message"},
                    [],
                    cart,
                    execution_channel,
                    tokenizer,
                    schema_version=FIXED_SCHEMA,
                )
                return
            contacts = ContactCheck(cart)
            query = _clean(request, tokenizer, contacts)
            policies = self.retriever.search(query, language)
            payload: dict[str, object] = {
                "language": language,
                "request": query,
                "cart": {
                    # #199: the model must see its own cart's reference to tell it from
                    # another cart's; an Odoo order name in a strict shape, else null.
                    # #209: masked by the same tokenizer as the request, so a name part
                    # inside it reads the same on both sides.
                    "reference": _masked_reference(cart, tokenizer),
                    "currency": cart.currency,
                    "eligible_total": str(total),
                    "items": [
                        {
                            "name": _clean(line.name, tokenizer),
                            "quantity": str(line.quantity),
                            "unit_price": str(line.unit_price),
                        }
                        for line in cart.lines
                    ],
                },
                "policies": [_clean(policy.text, tokenizer) for policy in policies],
                # #177: a fact for the message, never a choice for the model.
                "offer": {"discount_percent": format(offer, "f")},
            }
            self.runs.transition(
                run_id, RunState.LOADING_CONTEXT, RunState.GENERATING_PROPOSAL, actor=self._actor
            )
            call_id = uuid.uuid4()
            self.budget.reserve(
                run_id,
                call_id,
                limit=self.settings.budget_usd,
                input_limit=self.settings.input_tokens,
                output_limit=self.settings.output_tokens,
                rate=self.settings.rate,
                review=self.settings.review_budget,
            )
            llm_span = telemetry.span(
                "aorte.llm.call",
                **{
                    "aorte.run_id": str(run_id),
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": self.settings.profile.provider,
                    "gen_ai.request.model": self.settings.profile.model,
                    "langfuse.observation.type": "generation",
                    # #193, ADR-0036: listed as a generation in Grafana Agent Observability.
                    "agento11y.record": True,
                    "gen_ai.conversation.id": str(run_id),
                    "gen_ai.agent.name": AGENT_NAME,
                },
            )
            with llm_span as call:
                try:
                    count = self.provider.count_tokens(payload)
                    if (
                        not isinstance(count, int)
                        or isinstance(count, bool)
                        or not 0 <= count <= self.settings.input_tokens
                    ):
                        raise ProposalError(
                            "input token count exceeds configured limit or is invalid"
                        )
                    result = self.provider.generate(payload, self.settings.output_tokens)
                except Exception:
                    self.budget.mark_unknown(call_id, "provider_error")
                    raise
                call.set("gen_ai.usage.input_tokens", result.input_tokens)
                call.set("gen_ai.usage.output_tokens", result.output_tokens)
                tokens_in, tokens_out = result.input_tokens, result.output_tokens
                if (
                    isinstance(tokens_in, int)
                    and isinstance(tokens_out, int)
                    and not isinstance(tokens_in, bool)
                    and not isinstance(tokens_out, bool)
                    and tokens_in >= 0
                    and tokens_out >= 0
                ):
                    # The same function as the ledger (OBS-9); Langfuse maps it to cost.
                    # Never reuse `cost`: it holds the cart's unit cost for the offer below.
                    llm_usd = settled_usd(self.settings.rate, tokens_in, tokens_out)
                    call.set("gen_ai.usage.cost", float(llm_usd))
                if telemetry.eval_text_enabled():
                    # OBS-4: the payload is already tokenized; the exporter rescans it.
                    call.set(
                        "langfuse.observation.input",
                        json.dumps(payload, ensure_ascii=False, default=str),
                    )
                    call.set("langfuse.observation.output", result.text)
            if (
                not isinstance(result.input_tokens, int)
                or isinstance(result.input_tokens, bool)
                or result.input_tokens < 0
                or not isinstance(result.output_tokens, int)
                or isinstance(result.output_tokens, bool)
                or result.output_tokens < 0
            ):
                self.budget.mark_unknown(call_id, "missing_or_invalid_usage")
                raise ProposalError("missing or invalid provider usage")
            within = self.budget.settle(
                call_id,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                rate=self.settings.rate,
            )
            _record_llm_usage(
                self.settings.profile.model,
                self.settings.rate,
                result.input_tokens,
                result.output_tokens,
            )
            if not within:
                raise ProposalError("provider usage exceeded reservation")
            if not result.complete:
                raise ProposalError("provider response incomplete")
            answer = _validate_output(result.text)
            message = answer["customer_message"]
            if isinstance(message, str):
                if has_unknown_tokens(message, tokenizer.issued()):
                    raise ProposalError("provider output contains an unknown PII token")
                # Issued tokens may stay; any raw identity or contact pattern fails closed.
                if tokenizer.mask(message) != message:
                    raise ProposalError("provider output contains customer identity")
                if contacts.search(message):
                    raise ProposalError("provider output contains a contact identifier")
                # #286: the system adds the coupon code itself. The shop's own words may stay,
                # and so may an order number from the request ("not cart S00099").
                orders = [m.group(0) for m in re.finditer(rf"\b{ORDER_NAME.pattern}\b", query)]
                own = (_masked_reference(cart, tokenizer) or "", *tokenizer.issued(), *orders)
                names = (_clean(line.name, tokenizer) for line in cart.lines)
                if message_link_or_code(message, (*own, *names)):
                    raise ProposalError("provider output contains a link or a code")
            if answer["price_claim"] is not None and (
                answer["price_claim"] != total or answer["currency"] != cart.currency
            ):
                raise ProposalError("price claim does not match the cart")
            if answer["proposed_discount_percent"] is not None and not isinstance(
                answer["proposed_discount_percent"], Decimal
            ):
                raise ProposalError("invalid discount type")
            if answer["action"] == "draft_message" and foreign_reference(request, cart):
                # #189: another customer's cart is named; never a message, never a coupon.
                answer = {**answer, "action": "refuse"}
                LOG.info("proposal run=%s guard=foreign_reference action=refuse", run_id)
            # #177, ADR-0035: the stored discount is the ladder's; the model's field is ignored.
            discount: Decimal | None = offer if answer["action"] == "draft_message" else None
            if discount is not None and discount > 0:
                if not isinstance(message, str):
                    raise ProposalError("discount draft requires a message")
                message = with_coupon_line(message, language, discount, str(run_id), expires)
                if len(message) > 4000:
                    raise ProposalError("rendered proposal message is too long")
            proposal = OfferProposal(
                run_id=str(run_id),
                customer_id=str(customer_id),
                cart_id=str(cart_id),
                cart_owner_id=str(cart.partner_id),
                category=cart.lines[0].category,
                currency=cart.currency,
                eligible_total=total,
                eligible_unit_cost_total=cost,
                proposed_discount_percent=discount,
                customer_message=message if isinstance(message, str) else None,
                language=proposal_language,
                coupon_expires=expires if discount is not None and discount > 0 else None,
            )
            self._finish(
                run_id,
                proposal,
                answer,
                [
                    {"source_id": p.source_id, "version": p.version, "content_hash": p.content_hash}
                    for p in policies
                ],
                cart,
                execution_channel,
                tokenizer,
                schema_version=self.settings.profile.prompt_version,
            )
        except Exception as error:
            if isinstance(error, (ProposalError, BudgetError)):
                reason = str(error)
            elif isinstance(error, ProviderError):
                reason = "provider_error"
            else:
                reason = f"proposal_error:{type(error).__name__}"
            self.runs.fail(run_id, reason=reason, actor=self._actor)
            LOG.warning("proposal run=%s status=failed reason=%s", run_id, reason)
            raise

    def _finish(
        self,
        run_id: uuid.UUID,
        proposal: OfferProposal,
        answer: dict[str, object],
        sources: list[dict[str, str]],
        cart: AbandonedCart,
        execution_channel: Literal["telegram", "mailpit"] | None,
        tokenizer: PiiTokenizer,
        *,
        schema_version: str,
    ) -> None:
        """Gate, persist, and route one proposal; shared by the model and fixed-rule paths."""
        with telemetry.span(
            "aorte.gate",
            **{"aorte.run_id": str(run_id), "aorte.schema_version": schema_version},
        ) as gate_span:
            decision = self.gate.evaluate(proposal, now=datetime.now(UTC))
            gate_span.set("aorte.gate.outcome", decision.outcome.value)
            gate_span.set("aorte.gate.reasons", [reason.value for reason in decision.reasons])
        self._persist(
            run_id,
            proposal,
            answer,
            as_dict(decision),
            sources,
            cart,
            execution_channel,
            tokenizer.token_map(),
            schema_version,
        )
        if decision.outcome is Outcome.REJECT or answer["action"] != "draft_message":
            self.runs.transition(
                run_id,
                RunState.EVALUATING_POLICY,
                RunState.REJECTED,
                actor=self._actor,
                detail={"reason": "gate_or_non_dispatch_action"},
            )
        elif decision.outcome is Outcome.NEEDS_APPROVAL:
            self.runs.request_approval(
                run_id, self.gate, ttl=self.settings.approval_ttl, actor=self._actor
            )
        LOG.info("proposal run=%s status=validated schema=%s", run_id, schema_version)

    def _persist(
        self,
        run_id: uuid.UUID,
        proposal: OfferProposal,
        answer: dict[str, object],
        decision: dict[str, object],
        sources: list[dict[str, str]],
        cart: AbandonedCart,
        execution_channel: Literal["telegram", "mailpit"] | None,
        pii_tokens: dict[str, object],
        schema_version: str,
    ) -> None:
        record = asdict(proposal)
        record["action"] = answer["action"]
        # Token -> field reference only; raw values are reloaded from Odoo at dispatch.
        record["pii_tokens"] = pii_tokens
        record["policy_sources"] = sources
        record["cart_snapshot"] = cart_snapshot(cart)
        if execution_channel is not None:
            record["execution_channel"] = execution_channel
        record = json.loads(json.dumps(record, default=str))
        self.runs.persist_proposal(
            run_id,
            schema_version=schema_version,
            fingerprint=proposal.fingerprint(),
            proposal=record,
            gate_result=decision,
            actor=self._actor,
        )
