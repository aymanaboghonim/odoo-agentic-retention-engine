"""#231: close ERP runs that wait for an operator after their cart changed (spec AS-8).

A run in `received` or `evaluating_policy` blocks its customer in the scan (`active_run`).
When the cart is gone, no longer abandoned, or different from the proposal's snapshot, no
execution could ever pass the cart check, so the worker ends the run instead of leaving it
open. It ends a run only on positive evidence: an Odoo read error leaves the run as it is.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import sqlalchemy as sa
from sqlalchemy import Engine

from engine.approval_data import snapshot_hash
from engine.db import RunRepository, StaleRunState, agent_proposals, runs
from engine.odoo import AbandonedCart, cart_snapshot
from engine.runs import RunState

LOG = logging.getLogger(__name__)
CART_GONE = "cart_no_longer_abandoned"
CART_CHANGED = "cart_changed_before_execution"


class CartReloader(Protocol):
    def get_abandoned_cart(self, order_id: int, *, now: datetime) -> AbandonedCart | None: ...


@dataclass(frozen=True)
class SweepResult:
    checked: int
    closed: int


def close_changed_cart_runs(
    engine: Engine, reader: CartReloader, *, now: datetime, limit: int
) -> SweepResult:
    """End up to `limit` waiting ERP runs whose cart no longer matches; oldest first."""
    if now.tzinfo is None or not 1 <= limit <= 1000:
        raise ValueError("sweep time must be timezone-aware and limit must be 1 to 1000")
    waiting = (RunState.RECEIVED.value, RunState.EVALUATING_POLICY.value)
    with engine.connect() as conn:
        rows = conn.execute(
            sa.select(runs.c.id, runs.c.state, runs.c.trigger_ref, agent_proposals.c.proposal)
            .outerjoin(agent_proposals, agent_proposals.c.run_id == runs.c.id)
            .where(runs.c.trigger_type == "erp", runs.c.state.in_(waiting))
            .order_by(runs.c.updated_at, runs.c.id)
            .limit(limit)
        ).all()
    repo = RunRepository(engine)
    closed = 0
    for run_id, state, trigger_ref, proposal in rows:
        order_id = _order_id(trigger_ref, proposal)
        if order_id is None:
            continue
        try:
            cart = reader.get_abandoned_cart(order_id, now=now)
        except Exception:  # noqa: BLE001 - a failed read is no evidence; try again next pass
            LOG.warning("stage=stale-runs status=read_failed run=%s", run_id)
            continue
        reason = _reason(RunState(state), cart, proposal)
        if reason is not None and _close(repo, run_id, RunState(state), reason):
            closed += 1
    return SweepResult(len(rows), closed)


def _order_id(trigger_ref: str, proposal: Mapping[str, object] | None) -> int | None:
    raw = proposal.get("cart_id") if proposal else trigger_ref.partition(":")[2]
    text = str(raw)
    return int(text) if text.isdigit() and int(text) > 0 else None


def _reason(
    state: RunState, cart: AbandonedCart | None, proposal: Mapping[str, object] | None
) -> str | None:
    if cart is None:
        return CART_GONE
    if state is RunState.EVALUATING_POLICY:
        expected = proposal.get("cart_snapshot") if proposal else None
        if not isinstance(expected, dict) or snapshot_hash(expected) != snapshot_hash(
            cart_snapshot(cart)
        ):
            return CART_CHANGED
    return None


def _close(repo: RunRepository, run_id: uuid.UUID, state: RunState, reason: str) -> bool:
    new = RunState.CANCELLED if state is RunState.RECEIVED else RunState.REJECTED
    try:
        repo.transition(
            run_id, state, new, actor="worker", detail={"reason": reason}, outcome=reason
        )
    except StaleRunState:
        return False  # an operator moved it first
    LOG.info("stage=stale-runs status=closed run=%s reason=%s", run_id, reason)
    return True
