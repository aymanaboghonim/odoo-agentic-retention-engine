"""#220, ADR-0041: the worker proposes and executes ERP runs (spec worker-execution.md, WE-*).

The rules stay in `ProposalService` and `ExecutionService`, the same code that the operator CLI
runs. This module only picks runs, bounds each pass and keeps one failure away from the others.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal, Protocol, cast

import sqlalchemy as sa
from sqlalchemy import Engine

from engine.channels import MailpitEmailAdapter
from engine.contact_rules import ContactRules
from engine.db import RunKey, RunRepository, StaleRunState
from engine.erp_services import LazyProvider, LazyRetriever, NoSyntheticDispatch
from engine.execution import (
    AllowlistedDispatcher,
    CustomerBusy,
    EngineHeldError,
    ErpExecution,
    ExecutionHeld,
    ExecutionService,
    ExecutionSettings,
    OutsideContactHours,
)
from engine.gate_ledger import PostgresGateLedger
from engine.odoo import (
    AbandonedCart,
    JsonTwoClient,
    OdooCouponCreator,
    OdooReader,
    OdooSettings,
)
from engine.policy import Gate, GateConfig
from engine.privacy import AllowlistGuard, PrivacySettings
from engine.proposal import ProposalService, ProposalSettings
from engine.proposal_budget import ReviewBudget, settled_usd
from engine.proposal_provider import make_client
from engine.retrieval import LocalE5Embedder, PostgresRetriever
from engine.runtime_state import EngineHalted, RuntimeGuard, RuntimeState

LOG = logging.getLogger(__name__)
WORKER_ACTOR = "worker"
CHANNEL: Literal["mailpit"] = "mailpit"
REQUEST = "Please remind me about my cart."
MODES = ("off", "propose", "execute")


@dataclass(frozen=True)
class WorkerRunSettings:
    """WE-1: no defaults. `propose` only prepares offers; `execute` also sends them."""

    send: bool
    max_proposals: int
    max_sends: int
    daily_model_budget: Decimal
    interrupted_after: timedelta

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> WorkerRunSettings | None:
        mode = env.get("WORKER_RUNS", "").strip()
        if mode not in MODES:
            raise ValueError("WORKER_RUNS must be off, propose or execute")
        if mode == "off":
            return None
        if env.get("SCAN_MODE", "").strip() != "erp":
            raise ValueError("WORKER_RUNS needs SCAN_MODE=erp")
        try:
            budget = Decimal(env.get("WORKER_DAILY_MODEL_BUDGET_USD", "").strip())
        except InvalidOperation as error:
            raise ValueError("WORKER_DAILY_MODEL_BUDGET_USD must be a number") from error
        if not budget.is_finite() or budget <= 0:
            raise ValueError("WORKER_DAILY_MODEL_BUDGET_USD must be positive")
        return cls(
            mode == "execute",
            _bounded(env, "WORKER_MAX_PROPOSALS", 1, 50),
            _bounded(env, "WORKER_MAX_SENDS", 1, 50),
            budget,
            timedelta(minutes=_bounded(env, "WORKER_INTERRUPTED_MINUTES", 10, 1440)),
        )


def _bounded(env: Mapping[str, str], name: str, low: int, high: int) -> int:
    raw = env.get(name, "").strip()
    if not (raw.isascii() and raw.isdigit()) or not low <= int(raw) <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    return int(raw)


class CartReader(Protocol):
    def get_cart(self, order_id: int) -> AbandonedCart | None: ...
    def get_abandoned_cart(self, order_id: int, *, now: datetime) -> AbandonedCart | None: ...


@dataclass
class PassReport:
    interrupted: int = 0
    proposed: int = 0
    sent: int = 0
    waiting: int = 0
    failed: int = 0
    failures: dict[str, int] = field(default_factory=dict)

    def fail(self, error: Exception) -> None:
        self.failed += 1
        name = type(error).__name__
        self.failures[name] = self.failures.get(name, 0) + 1


class WorkerRuns:
    """One bounded pass per scan interval: recover, then send, then propose."""

    def __init__(
        self,
        engine: Engine,
        reader: CartReader,
        settings: WorkerRunSettings,
        proposals: ProposalSettings,
        proposer: Callable[[ProposalSettings], ProposalService],
        execution: ExecutionService | None,
        runtime: RuntimeGuard,
        stop: threading.Event,
        *,
        page_size: int,
        warm_up: Callable[[], object] = lambda: None,
    ) -> None:
        reservation = settled_usd(proposals.rate, proposals.input_tokens, proposals.output_tokens)
        if reservation > min(settings.daily_model_budget, proposals.budget_usd):
            raise ValueError("the model budgets do not cover one proposal call")
        if settings.send and execution is None:
            raise ValueError("WORKER_RUNS=execute needs an execution service")
        self._engine = engine
        self._repo = RunRepository(engine)
        self._reader = reader
        self._settings = settings
        self._proposals = proposals
        self._proposer = proposer
        self._execution = execution if settings.send else None
        self._runtime = runtime
        self._stop = stop
        self._page_size = page_size
        self._warm_up = warm_up
        self._reservation = reservation
        # Where the last pass stopped, so runs that must wait never block those behind them.
        self._after: dict[str, RunKey] = {}

    def run_pass(self, now: datetime) -> PassReport:
        report = PassReport()
        report.interrupted = self._repo.close_interrupted(
            before=now - self._settings.interrupted_after, actor=WORKER_ACTOR
        )
        if self._execution is not None:
            self._send(self._execution, report)
        self._propose(report)
        LOG.info(
            "stage=worker-runs interrupted=%d sent=%d proposed=%d waiting=%d failed=%d reasons=%s",
            report.interrupted,
            report.sent,
            report.proposed,
            report.waiting,
            report.failed,
            ",".join(f"{name}:{count}" for name, count in sorted(report.failures.items())),
        )
        return report

    def _queue(self, name: str, keys: list[RunKey]) -> list[RunKey]:
        after = self._after.get(name)
        if after is not None:
            keys = [k for k in keys if k > after] + [k for k in keys if k <= after]
        return keys[: self._page_size]

    def _stopped(self) -> bool:
        return self._stop.is_set() or self._runtime.state() is RuntimeState.HALTED

    def _send(self, execution: ExecutionService, report: PassReport) -> None:
        used = 0
        for key in self._queue("send", self._repo.runs_to_execute(channel=CHANNEL)):
            if used >= self._settings.max_sends or self._stopped():
                return
            self._after["send"] = key
            try:
                execution.execute_erp(key.run_id)
            except OutsideContactHours, EngineHeldError, CustomerBusy:
                report.waiting += 1  # WE-8: the run is unchanged and does not use the limit
                continue
            except ExecutionHeld as error:
                report.fail(error)  # an uncertain result: reconciliation owns it (WE-9)
            except Exception as error:  # noqa: BLE001 - WE-9: the other runs must go on
                report.fail(error)
                LOG.warning("stage=worker-send run=%s reason=%s", key.run_id, type(error).__name__)
            else:
                report.sent += 1
            used += 1

    def _propose(self, report: PassReport) -> None:
        used = 0
        for key in self._queue("propose", self._repo.runs_to_propose()):
            if used >= self._settings.max_proposals or self._stopped():
                return
            now = datetime.now(UTC)
            service = self._proposer(self._proposals)
            if self._runtime.state() is not RuntimeState.FALLBACK:
                budget = self._budget_today(now)
                if budget is None:
                    LOG.warning("stage=worker-propose status=waiting reason=daily_model_budget")
                    return
                try:
                    self._warm_up()
                except Exception as error:  # noqa: BLE001 - no run may fail for a missing model
                    LOG.warning("stage=worker-propose status=waiting reason=embedding_model")
                    report.fail(error)
                    return
                service = self._proposer(replace(self._proposals, review_budget=budget))
            self._after["propose"] = key
            try:
                customer, order = (int(part) for part in key.trigger_ref.split(":", 1))
                cart = self._reader.get_abandoned_cart(order, now=now)
                if cart is None or cart.partner_id != customer:
                    report.waiting += 1  # AS-8 closes the run when its cart is gone
                    continue
                service.generate(
                    key.run_id,
                    customer_id=customer,
                    cart_id=order,
                    language=language_of(cart),
                    request=REQUEST,
                    execution_channel=CHANNEL,
                )
            except StaleRunState, EngineHalted:
                report.waiting += 1  # WE-2: an operator took it first, or the engine halted
                continue
            except Exception as error:  # noqa: BLE001 - WE-9: the other runs must go on
                report.fail(error)
                LOG.warning(
                    "stage=worker-propose run=%s reason=%s", key.run_id, type(error).__name__
                )
            else:
                report.proposed += 1
            used += 1

    def _budget_today(self, now: datetime) -> ReviewBudget | None:
        """WE-7: today's budget (UTC), or None when it cannot cover one more call.

        Checked before a run changes state, because `ProposalService` fails a run that has no
        budget. A changed setting applies from the next day: a stored limit never changes.
        """
        review_id = f"worker:{now.astimezone(UTC).date().isoformat()}"
        with self._engine.connect() as conn:
            stored = conn.execute(
                sa.text("SELECT limit_usd FROM proposal_review_budgets WHERE id=:id"),
                {"id": review_id},
            ).scalar_one_or_none()
            used = conn.execute(
                sa.text(
                    "SELECT COALESCE(SUM(GREATEST(reserved_usd, "
                    "COALESCE(actual_usd, reserved_usd))), 0) "
                    "FROM proposal_calls WHERE review_id=:id"
                ),
                {"id": review_id},
            ).scalar_one()
        limit = cast(Decimal, stored) if stored is not None else self._settings.daily_model_budget
        if used + self._reservation > limit:
            return None
        return ReviewBudget(review_id, limit)


def language_of(cart: AbandonedCart) -> Literal["en", "ar"]:
    return "ar" if (cart.language or "").lower().startswith("ar") else "en"


def build_worker_runs(
    engine: Engine,
    reader: OdooReader,
    settings: WorkerRunSettings,
    env: Mapping[str, str],
    runtime: RuntimeGuard,
    stop: threading.Event,
    *,
    page_size: int,
) -> WorkerRuns:
    """Validate every setting at startup (fail closed), before the first run is touched."""
    proposals = ProposalSettings.from_env(env)
    if not proposals.erp_enabled:
        raise ValueError("WORKER_RUNS needs PROPOSAL_ERP_MODE=YES")
    if not env.get(proposals.profile.key_env, "").strip():
        raise ValueError(f"WORKER_RUNS needs {proposals.profile.key_env}")
    gate = Gate(GateConfig.from_env(env), PostgresGateLedger(engine))
    retriever = LazyRetriever(lambda: PostgresRetriever(engine, LocalE5Embedder()))
    provider = LazyProvider(lambda: make_client(proposals.profile, env))
    execution = None
    if settings.send:
        execution_settings = ExecutionSettings.from_env(env)
        if not execution_settings.erp_enabled:
            raise ValueError("WORKER_RUNS=execute needs EXECUTION_ERP_MODE=YES")
        allowlist = AllowlistGuard.from_env(env)
        if not (allowlist.domains or allowlist.emails):
            raise ValueError("WORKER_RUNS=execute needs an email allowlist")
        host = env.get("ERP_MAILPIT_SMTP_HOST", "mailpit").strip() or "mailpit"
        execution = ExecutionService(
            engine,
            reader,
            gate,
            OdooCouponCreator(JsonTwoClient(OdooSettings.from_env(env))),
            NoSyntheticDispatch(),
            execution_settings,
            actor=WORKER_ACTOR,
            runtime=runtime,
            erp=ErpExecution(
                PrivacySettings.from_env(env),
                allowlist,
                AllowlistedDispatcher(
                    allowlist, None, MailpitEmailAdapter(host, 1025, allow_private_service=True)
                ),
                reader.verify_loyalty_module_installed,
                ContactRules.from_env(env),
            ),
        )

    def proposer(current: ProposalSettings) -> ProposalService:
        return ProposalService(
            engine, reader, retriever, provider, gate, current, runtime=runtime, actor=WORKER_ACTOR
        )

    return WorkerRuns(
        engine,
        reader,
        settings,
        proposals,
        proposer,
        execution,
        runtime,
        stop,
        page_size=page_size,
        warm_up=retriever.load,
    )
