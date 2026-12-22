"""#220, ADR-0041: the worker proposes and executes ERP runs (WE-1..WE-11, worker-execution.md)."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
import sqlalchemy as sa
from test_privacy_consent_retention import (
    ALLOW,
    ANY_HOUR,
    PRIVACY,
    Coupons,
    Erp,
    Policies,
    Provider,
    Recipients,
    Unused,
    customers,
    db,
    erp_run,
    gate,
    make_cart,
    settings,
)

from engine.db import RunRepository
from engine.execution import (
    CustomerBusy,
    ErpExecution,
    ExecutionService,
    ExecutionSettings,
    KnownNotSent,
)
from engine.fixed_rule import FIXED_SCHEMA
from engine.odoo import AbandonedCart
from engine.proposal import ProposalService, ProposalSettings
from engine.runs import RunState
from engine.runtime_state import RuntimeGuard, RuntimeSnapshot, RuntimeState
from engine.worker_runs import WORKER_ACTOR, WorkerRuns, WorkerRunSettings, language_of

__all__ = ["customers", "db"]  # fixtures
LADDER = '{"50": "12"}'  # 12% is above the auto-approve limit (10%)
ENV = {
    "WORKER_RUNS": "execute",
    "SCAN_MODE": "erp",
    "WORKER_MAX_PROPOSALS": "3",
    "WORKER_MAX_SENDS": "5",
    "WORKER_DAILY_MODEL_BUDGET_USD": "0.50",
    "WORKER_INTERRUPTED_MINUTES": "30",
}


class Carts:
    """Odoo double for several customers' carts."""

    def __init__(self) -> None:
        self.carts: dict[int, AbandonedCart] = {}

    def get_cart(self, order_id: int) -> AbandonedCart | None:
        return self.carts.get(order_id)

    def get_abandoned_cart(self, order_id: int, *, now: datetime) -> AbandonedCart | None:
        return self.carts.get(order_id)


class World:
    """Only this test's runs reach the worker, whatever else the shared database holds."""

    def __init__(self, engine: sa.Engine, customers: list[int], monkeypatch: Any) -> None:
        self.db = engine
        self.customers = customers
        self.repo = RunRepository(engine)
        self.reader = Carts()
        self.provider = Provider()
        self.coupons = Coupons()
        self.recipients = Recipients()
        self.state = RuntimeState.ACTIVE
        self.gate = gate()
        self.contact = ANY_HOUR
        self.stop = threading.Event()
        self.runs: list[uuid.UUID] = []
        self.warm_up: Callable[[], object] = lambda: None
        for name in ("runs_to_execute", "runs_to_propose"):
            original = getattr(RunRepository, name)

            def own(repo: RunRepository, *, _original: Any = original, **kwargs: Any) -> list[Any]:
                return [key for key in _original(repo, **kwargs) if key.run_id in self.runs]

            monkeypatch.setattr(RunRepository, name, own)

    def add(self, **cart: Any) -> Erp:
        ctx = erp_run(self.db, self.customers, **cart)
        self.reader.carts[ctx.order] = ctx.reader.cart
        self.runs.append(ctx.run_id)
        return ctx

    def guard(self) -> RuntimeGuard:
        return RuntimeGuard(
            lambda: RuntimeSnapshot(self.state, "test", "test", datetime.now(UTC), 1)
        )

    def execution(self, actor: str = "worker") -> ExecutionService:
        return ExecutionService(
            self.db,
            self.reader,
            self.gate,
            self.coupons,
            Unused(),
            ExecutionSettings(False, 1, erp_enabled=True),
            actor=actor,
            runtime=self.guard(),
            erp=ErpExecution(PRIVACY, ALLOW, self.recipients, lambda: None, self.contact),
        )

    def proposer(self, current: ProposalSettings) -> ProposalService:
        return ProposalService(
            self.db,
            self.reader,
            Policies(),
            self.provider,
            self.gate,
            current,
            runtime=self.guard(),
            actor=WORKER_ACTOR,
        )

    def worker(self, page_size: int = 50, **changes: Any) -> WorkerRuns:
        chosen = WorkerRunSettings.from_env(ENV)
        assert chosen is not None
        # The daily budget is shared by the whole database; keep other tests out of the way.
        return WorkerRuns(
            self.db,
            self.reader,
            replace(chosen, daily_model_budget=Decimal("900"), **changes),
            settings(),
            self.proposer,
            self.execution(),
            self.guard(),
            self.stop,
            page_size=page_size,
            warm_up=lambda: self.warm_up(),
        )

    def state_of(self, run_id: uuid.UUID) -> RunState:
        return self.repo.get_run(run_id).state


@pytest.fixture
def world(db: sa.Engine, customers: list[int], monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    def clear() -> None:
        with db.begin() as conn:
            conn.execute(sa.text("DELETE FROM proposal_calls WHERE review_id LIKE 'worker:%'"))
            conn.execute(sa.text("DELETE FROM proposal_review_budgets WHERE id LIKE 'worker:%'"))

    clear()
    yield World(db, customers, monkeypatch)
    clear()


def now() -> datetime:
    return datetime.now(UTC)


def test_worker_runs_setting_has_no_default() -> None:
    """WE-1, WE-6: a missing, unknown or unbounded setting stops the worker."""
    assert WorkerRunSettings.from_env({"WORKER_RUNS": "off"}) is None
    chosen = WorkerRunSettings.from_env({**ENV, "WORKER_RUNS": "propose"})
    assert chosen is not None and chosen.send is False
    for name, value in (
        ("WORKER_RUNS", ""),
        ("WORKER_RUNS", "yes"),
        ("SCAN_MODE", "synthetic"),
        ("WORKER_MAX_PROPOSALS", ""),
        ("WORKER_MAX_PROPOSALS", "0"),
        ("WORKER_MAX_SENDS", "51"),
        ("WORKER_DAILY_MODEL_BUDGET_USD", ""),
        ("WORKER_DAILY_MODEL_BUDGET_USD", "NaN"),
        ("WORKER_INTERRUPTED_MINUTES", "1"),
    ):
        with pytest.raises(ValueError, match=name if name != "SCAN_MODE" else "SCAN_MODE"):
            WorkerRunSettings.from_env({**ENV, name: value})


def test_worker_proposes_then_sends_on_the_next_pass(world: World) -> None:
    ctx = world.add(language="ar_001")
    worker = world.worker()
    first = worker.run_pass(now())
    assert (first.proposed, first.sent) == (1, 0)
    assert world.state_of(ctx.run_id) is RunState.EVALUATING_POLICY
    assert world.provider.payloads[-1]["language"] == "ar"
    second = worker.run_pass(now())
    assert (second.proposed, second.sent) == (0, 1)
    assert world.state_of(ctx.run_id) is RunState.COMPLETED
    worker.run_pass(now())
    assert len(world.recipients.sent) == 1


def test_propose_mode_never_sends(world: World) -> None:
    """WE-1: `propose` prepares offers and leaves the sending to a person."""
    ctx = world.add()
    worker = world.worker(send=False)
    worker.run_pass(now())
    worker.run_pass(now())
    _, *rest = world.repo.get_events(ctx.run_id)
    assert {event.actor for event in rest} == {WORKER_ACTOR}
    assert world.state_of(ctx.run_id) is RunState.EVALUATING_POLICY
    assert world.recipients.sent == []


def test_worker_leaves_pending_approval_alone(world: World) -> None:
    """WE-4: above the auto-approve limit nothing goes out until a person approves."""
    world.gate = gate(LADDER)
    ctx, refused = world.add(), world.add()
    worker = world.worker()
    for _ in range(3):
        worker.run_pass(now())
    assert world.state_of(ctx.run_id) is RunState.AWAITING_APPROVAL
    assert world.coupons.calls == 0 and world.recipients.sent == []
    pending = {item["run_id"]: item["snapshot_hash"] for item in world.repo.pending_approvals()}
    for run, decision in ((ctx.run_id, "approve"), (refused.run_id, "reject")):
        world.repo.decide_approval(
            run, token=pending[str(run)], decision=decision, actor="approver-1"
        )
    worker.run_pass(now())
    assert world.state_of(ctx.run_id) is RunState.COMPLETED
    assert world.state_of(refused.run_id) is RunState.REJECTED
    assert world.coupons.calls == 1 and len(world.recipients.sent) == 1


def test_worker_obeys_runtime_state(world: World) -> None:
    """WE-5: halted does nothing; fallback uses the fixed rule and holds model offers."""
    model_offer = world.add()
    worker = world.worker()
    worker.run_pass(now())
    fresh = world.add()
    world.state = RuntimeState.HALTED
    report = worker.run_pass(now())
    assert (report.sent, report.proposed) == (0, 0)
    assert world.state_of(fresh.run_id) is RunState.RECEIVED
    world.state = RuntimeState.FALLBACK
    calls = world.provider.generated
    worker.run_pass(now())
    worker.run_pass(now())
    assert world.provider.generated == calls
    assert world.state_of(model_offer.run_id) is RunState.EVALUATING_POLICY
    assert world.state_of(fresh.run_id) is RunState.COMPLETED
    with world.db.connect() as conn:
        schema = conn.execute(
            sa.text("SELECT schema_version FROM agent_proposals WHERE run_id=:id"),
            {"id": fresh.run_id},
        ).scalar_one()
    assert schema == FIXED_SCHEMA


def test_worker_pass_is_bounded(world: World) -> None:
    """WE-6, and the stop signal: no new run starts after it."""
    for _ in range(3):
        world.add()
    worker = world.worker(max_proposals=2, max_sends=1)
    assert worker.run_pass(now()).proposed == 2
    second = worker.run_pass(now())
    assert (second.sent, second.proposed) == (1, 1)
    world.stop.set()
    third = worker.run_pass(now())
    assert (third.sent, third.proposed) == (0, 0)


def test_daily_budget_leaves_runs_waiting(world: World) -> None:
    """WE-7: no budget left means no state change; a new setting applies the next day."""
    first, second = world.add(), world.add()
    one_call = world.worker()._reservation
    small = world.worker()
    small._settings = replace(small._settings, daily_model_budget=one_call)
    assert small.run_pass(now()).proposed == 1
    assert world.state_of(first.run_id) is RunState.EVALUATING_POLICY
    assert world.state_of(second.run_id) is RunState.RECEIVED
    assert len(world.repo.get_events(second.run_id)) == 1
    raised = world.worker()  # a higher limit on the same day keeps today's stored limit
    raised.run_pass(now())
    assert world.state_of(second.run_id) is RunState.RECEIVED
    with pytest.raises(ValueError, match="do not cover"):
        WorkerRuns(
            world.db,
            world.reader,
            replace(small._settings, daily_model_budget=one_call / 2),
            settings(),
            world.proposer,
            world.execution(),
            world.guard(),
            world.stop,
            page_size=1,
        )


def test_waiting_run_does_not_block_the_queue(world: World) -> None:
    """WE-8: with one run checked per pass, the second still goes out."""
    # Riyadh and a zone 12 hours away: a window of one hour is open in one of them only.
    local = datetime.now(ANY_HOUR.shop_timezone)
    world.contact = replace(ANY_HOUR, start_hour=local.hour, end_hour=local.hour + 1)
    waiting = world.add(partner_timezone="Pacific/Honolulu")
    ready = world.add()
    proposer = world.worker(send=False)
    proposer.run_pass(now())
    worker = world.worker(page_size=1)
    before = world.repo.get_events(waiting.run_id)
    assert worker.run_pass(now()).waiting == 1
    assert worker.run_pass(now()).sent == 1
    assert world.repo.get_events(waiting.run_id) == before
    assert world.state_of(ready.run_id) is RunState.COMPLETED


def test_failing_run_does_not_stop_the_pass(world: World) -> None:
    """WE-9: a refused run and a provider error leave the other runs alone."""
    changed, good = world.add(), world.add()
    worker = world.worker()
    worker.run_pass(now())
    world.reader.carts[changed.order] = make_cart(
        changed.customer, changed.order, amount_total=Decimal("90"), currency="EUR"
    )
    report = worker.run_pass(now())
    assert (report.sent, report.failed) == (1, 1)
    assert world.state_of(changed.run_id) is RunState.REJECTED
    assert world.state_of(good.run_id) is RunState.COMPLETED
    bad, fine = world.add(), world.add()
    world.reader.carts[bad.order] = replace(world.reader.carts[bad.order], lines=())
    report = worker.run_pass(now())
    assert (report.proposed, report.failed) == (1, 1)
    assert world.state_of(fine.run_id) is RunState.EVALUATING_POLICY


@pytest.mark.parametrize(
    ("failure", "state"),
    [(TimeoutError("lost"), RunState.EXECUTING), (KnownNotSent("refused"), RunState.FAILED)],
)
def test_worker_never_resends(world: World, failure: Exception, state: RunState) -> None:
    """WE-9: an uncertain send is held for reconciliation, also after the interrupted timeout."""
    ctx = world.add()
    world.recipients.failure = failure
    worker = world.worker()
    for _ in range(4):
        worker.run_pass(now())
    worker.run_pass(now() + timedelta(days=1))
    assert len(world.recipients.sent) == 1
    assert world.state_of(ctx.run_id) is state


def test_missing_embedding_model_fails_no_run(world: World) -> None:
    ctx = world.add()

    def broken() -> None:
        raise OSError("model files are missing")

    world.warm_up = broken
    assert world.worker().run_pass(now()).failed == 1
    assert world.state_of(ctx.run_id) is RunState.RECEIVED


def test_worker_and_cli_race_has_one_winner(world: World) -> None:
    """WE-2: many executors, one message; many proposers, one model call."""
    ctx = world.add()
    workers = [world.worker() for _ in range(4)]
    with ThreadPoolExecutor(4) as pool:
        reports = list(pool.map(lambda worker: worker.run_pass(now()), workers))
    # A fast worker may send in the same round only what another one proposed: never twice.
    assert sum(report.proposed for report in reports) == 1
    assert world.provider.generated == 1

    def execute(actor: str) -> bool:
        try:
            world.execution(actor).execute_erp(ctx.run_id)
            return True
        except Exception:  # noqa: BLE001 - every loser is refused in some way
            return False

    if world.state_of(ctx.run_id) is RunState.EVALUATING_POLICY:
        with ThreadPoolExecutor(4) as pool:
            assert sum(pool.map(execute, ["worker", "erp-operator"] * 2)) == 1
    assert len(world.recipients.sent) == 1
    assert world.state_of(ctx.run_id) is RunState.COMPLETED


def test_same_customer_executions_are_serialized(world: World) -> None:
    """WE-3: while one run of a customer executes, another one is refused and unchanged."""
    ctx = world.add()
    world.worker(send=False).run_pass(now())
    before = world.repo.get_events(ctx.run_id)
    other = RunRepository(world.db)
    with other.customer_lock(str(ctx.customer)) as locked:
        assert locked
        with pytest.raises(CustomerBusy):
            world.execution("erp-operator").execute_erp(ctx.run_id)
        assert world.worker().run_pass(now()).waiting == 1
        with other.customer_lock("another-customer") as free:
            assert free
    assert world.repo.get_events(ctx.run_id) == before
    assert world.worker().run_pass(now()).sent == 1


def _force(world: World, run_id: uuid.UUID, state: RunState, age: timedelta) -> None:
    with world.db.begin() as conn:
        conn.execute(
            sa.text("UPDATE runs SET state=:s, updated_at=:t WHERE id=:id"),
            {"s": state.value, "t": now() - age, "id": run_id},
        )


def _effect(world: World, run_id: uuid.UUID, effect: str, status: str, age: timedelta) -> None:
    with world.db.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO execution_claims (run_id, claim_id, binding_hash, created_at) "
                "VALUES (:id, :claim, :hash, :t) ON CONFLICT DO NOTHING"
            ),
            {"id": run_id, "claim": uuid.uuid4(), "hash": "a" * 64, "t": now() - age},
        )
        conn.execute(
            sa.text(
                "INSERT INTO execution_effects (run_id, effect, status, attempts, max_attempts, "
                "updated_at) VALUES (:id, :e, :s, 1, 1, :t)"
            ),
            {"id": run_id, "e": effect, "s": status, "t": now() - age},
        )


def test_interrupted_proposal_is_failed(world: World) -> None:
    """WE-10: only a run that has not moved for the set time is ended."""
    old, recent, waiting = world.add(), world.add(), world.add()
    _force(world, old.run_id, RunState.GENERATING_PROPOSAL, timedelta(hours=1))
    _force(world, recent.run_id, RunState.GENERATING_PROPOSAL, timedelta(minutes=5))
    _force(world, waiting.run_id, RunState.RECEIVED, timedelta(hours=1))
    world.repo.close_interrupted(before=now() - timedelta(minutes=30), actor="worker")
    run = world.repo.get_run(old.run_id)
    assert (run.state, run.failure_reason) == (RunState.FAILED, "interrupted")
    last = world.repo.get_events(old.run_id)[-1]
    assert (last.actor, last.detail) == ("worker", {"reason": "interrupted", "recovered": True})
    assert world.state_of(recent.run_id) is RunState.GENERATING_PROPOSAL
    assert world.state_of(waiting.run_id) is RunState.RECEIVED


def test_refused_model_answer_left_unrouted_is_never_sent(world: World) -> None:
    """WE-4, WE-10: a crash between storing and routing a refused proposal sends nothing."""
    ctx, normal = world.add(), world.add()
    world.worker(send=False).run_pass(now())
    with world.db.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE agent_proposals SET proposal = "
                "jsonb_set(proposal::jsonb, '{action}', '\"refuse\"')::json WHERE run_id=:id"
            ),
            {"id": ctx.run_id},
        )
    for run in (ctx, normal):
        _force(world, run.run_id, RunState.EVALUATING_POLICY, timedelta(hours=1))
    assert [k.run_id for k in world.repo.runs_to_execute(channel="mailpit")] == [normal.run_id]
    world.repo.close_interrupted(before=now() - timedelta(minutes=30), actor="worker")
    assert world.state_of(ctx.run_id) is RunState.FAILED
    assert world.state_of(normal.run_id) is RunState.EVALUATING_POLICY


@pytest.mark.parametrize(
    ("effects", "age", "state"),
    [
        ({}, 60, RunState.FAILED),
        ({"coupon": "confirmed"}, 60, RunState.FAILED),
        ({"coupon": "confirmed", "message": "not_sent"}, 60, RunState.FAILED),
        ({"coupon": "confirmed", "message": "confirmed"}, 60, RunState.COMPLETED),
        ({"coupon": "confirmed", "message": "started"}, 60, RunState.EXECUTING),
        ({"message": "unknown"}, 60, RunState.EXECUTING),
        ({"coupon": "confirmed"}, 5, RunState.EXECUTING),
    ],
)
def test_interrupted_execution_is_closed_without_a_resend(
    world: World, effects: dict[str, str], age: int, state: RunState
) -> None:
    """WE-10: uncertain effects stay with reconciliation; an unused coupon goes to REC-10."""
    ctx = world.add()
    _force(world, ctx.run_id, RunState.EXECUTING, timedelta(hours=1))
    for effect, status in effects.items():
        _effect(world, ctx.run_id, effect, status, timedelta(minutes=age))
    world.repo.close_interrupted(before=now() - timedelta(minutes=30), actor="worker")
    assert world.state_of(ctx.run_id) is state
    unused = state is RunState.FAILED and "coupon" in effects
    assert (ctx.run_id in world.repo.orphan_coupons(limit=1000)) is unused
    assert world.recipients.sent == []


def test_language_comes_from_the_odoo_partner() -> None:
    for language, expected in (("ar_001", "ar"), ("ar", "ar"), ("en_US", "en"), (None, "en")):
        assert language_of(make_cart(1, 1, language=language)) == expected
