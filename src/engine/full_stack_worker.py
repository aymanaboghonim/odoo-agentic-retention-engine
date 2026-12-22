from __future__ import annotations

import argparse
import logging
import os
import signal
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import Engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from engine import container_stats, telemetry
from engine.breaker import BreakerSettings, run_breaker
from engine.config import EngineConfig
from engine.contact_rules import cooldown_days_from_env
from engine.db import RunRepository, create_engine
from engine.odoo import JsonTwoClient, OdooReader, OdooSettings
from engine.privacy import CONSENT_CHANNELS, ConsentChannel, PrivacySettings
from engine.proposal_provider import profile_from_env
from engine.reconcile import ReconcileSettings, StageSettings
from engine.reconcile_evidence import (
    TIMEOUT_SECONDS,
    CouponDeactivator,
    CouponLookup,
    MailpitLookup,
    mailpit_api_url,
)
from engine.reconcile_stage import ReconcileStage
from engine.runtime_state import RuntimeGuard, RuntimeState, RuntimeStateRepository
from engine.stale_runs import close_changed_cart_runs
from engine.synthetic_scan import ErpCartScanner, SyntheticCartScanner
from engine.worker import GuardedScan, Heartbeat, ScanPage, run_scheduled_scans
from engine.worker_runs import WorkerRunSettings, build_worker_runs

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class WorkerSettings:
    """Validate expected service names; Compose must separately enforce isolation."""

    engine_url: str = field(repr=False)
    odoo_url: str = field(repr=False)
    instance_id: str
    page_size: int
    interval_seconds: int
    scan_mode: str = field(default="synthetic", repr=False)
    erp: ErpScanSettings | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> WorkerSettings:
        if env.get("FULL_STACK_SYNTHETIC_ISOLATED") != "YES":
            raise ValueError("FULL_STACK_SYNTHETIC_ISOLATED=YES is required")
        engine_url = EngineConfig.from_env(env).database_url
        odoo_url = env.get("ODOO_READONLY_DATABASE_URL", "")
        for raw, host, user, database in (
            (engine_url, "engine-db", "engine", "engine"),
            (odoo_url, "odoo-db", "odoo_ro", "odoo"),
        ):
            try:
                url = make_url(raw)
            except ArgumentError:
                raise ValueError(f"{host} database URL is invalid") from None
            if (
                url.drivername not in {"postgresql", "postgresql+psycopg"}
                or url.host != host
                or url.username != user
                or not url.password
                or url.database != database
                or url.port not in {None, 5432}
                or url.query
            ):
                raise ValueError(f"{host} must use the expected database name and role")
        try:
            instance_id = str(uuid.UUID(env["FULL_STACK_INSTANCE_ID"]))
            page_size = int(env.get("FULL_STACK_SCAN_PAGE_SIZE", "50"))
            interval = int(env.get("FULL_STACK_SCAN_INTERVAL_SECONDS", "60"))
        except (KeyError, ValueError) as error:
            raise ValueError("invalid full-stack instance ID or scan settings") from error
        if not 1 <= page_size <= 1000 or not 1 <= interval <= 86400:
            raise ValueError("full-stack scan bounds are invalid")
        mode = env.get("SCAN_MODE", "synthetic").strip() or "synthetic"
        if mode not in {"synthetic", "erp"}:
            raise ValueError("SCAN_MODE must be synthetic or erp")
        erp = ErpScanSettings.from_env(env) if mode == "erp" else None
        return cls(engine_url, odoo_url, instance_id, page_size, interval, mode, erp)


@dataclass(frozen=True)
class ErpScanSettings:
    """Q12 settings required before any generalized ERP scan; no defaults (fail closed)."""

    privacy: PrivacySettings
    channel: ConsentChannel
    cooldown_days: int
    max_runs_per_cart: int

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> ErpScanSettings:
        channel = env.get("ERP_SCAN_CHANNEL", "").strip()
        if channel not in CONSENT_CHANNELS:
            raise ValueError("ERP_SCAN_CHANNEL must be email or telegram")
        cooldown = cooldown_days_from_env(env)
        privacy = PrivacySettings.from_env(env)
        raw = env.get("CART_MAX_RUNS", "").strip()
        if not raw.isdigit() or not 1 <= int(raw) <= 100:
            raise ValueError("CART_MAX_RUNS must be an integer from 1 to 100 (PR-8)")
        return cls(
            privacy,
            "email" if channel == "email" else "telegram",
            cooldown,
            int(raw),
        )


class _ErpScanPage:
    """Adapt the ERP scanner to the shared loop; logs only counts, never customer data."""

    def __init__(self, scanner: ErpCartScanner) -> None:
        self._scanner = scanner

    def scan_page(self, *, now: datetime) -> tuple[int, int]:
        result = self._scanner.scan_page(now=now)
        LOG.info(
            "stage=erp-scan skipped=%s",
            ",".join(f"{reason}:{count}" for reason, count in result.skipped.items()),
        )
        return result.scanned, result.created


def build_scanner(settings: WorkerSettings, engine: Engine, reader: OdooReader) -> ScanPage:
    if settings.scan_mode == "erp":
        erp = settings.erp
        if erp is None:
            raise ValueError("ERP scan settings are missing")
        return _ErpScanPage(
            ErpCartScanner(
                engine,
                reader,
                erp.privacy,
                instance_id=settings.instance_id,
                page_size=settings.page_size,
                channel=erp.channel,
                cooldown_days=erp.cooldown_days,
                max_runs_per_cart=erp.max_runs_per_cart,
            )
        )
    return SyntheticCartScanner(
        engine, reader, instance_id=settings.instance_id, page_size=settings.page_size
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Scan review carts (SCAN_MODE=synthetic|erp)")
    parser.add_argument(
        "--once", action="store_true", help="scan exactly one bounded page and exit"
    )
    args = parser.parse_args(argv)
    # Logging first: the telemetry handler joins the root logger afterwards.
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = WorkerSettings.from_env(os.environ)
    breaker_settings = BreakerSettings.from_env(os.environ)  # None = off; invalid fails closed
    reconcile = ReconcileSettings.from_env(os.environ)  # #131: required, fail closed
    stage_settings = StageSettings.from_env(os.environ)  # #132: RECONCILE_STAGE required
    run_settings = WorkerRunSettings.from_env(os.environ)  # #220: WORKER_RUNS required
    tel = telemetry.configure_from_env(os.environ, service_name="aorte-worker")  # OBS-6
    # #178: LLM series at 0 before the first call.
    telemetry.prime_llm(profile_from_env(os.environ).model)
    reader = OdooReader(settings.odoo_url)
    if settings.scan_mode == "erp":
        reader.verify_readonly_role()
    else:
        reader.verify_synthetic_readonly_role()
    engine = create_engine(settings.engine_url)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda _signal, _frame: stop.set())
    try:
        runtime = RuntimeStateRepository(engine)
        # KS-3: a halted (or unreadable) runtime state creates no runs.
        heartbeat = Heartbeat()
        guard = RuntimeGuard(runtime)
        scanner = GuardedScan(build_scanner(settings, engine, reader), guard, heartbeat)
        repo = RunRepository(engine)
        register_run_gauges(repo, reconcile)
        stage = (
            build_reconcile_stage(repo, reconcile, stage_settings, os.environ)
            if stage_settings is not None
            else None
        )
        worker_runs = (
            build_worker_runs(
                engine,
                reader,
                run_settings,
                os.environ,
                guard,
                stop,
                page_size=settings.page_size,
            )
            if run_settings is not None
            else None
        )
        register_health_gauges(heartbeat, guard, stop)
        container_stats.register(os.environ)  # ADR-0033: on ECS only

        def maintenance() -> None:
            # Spec AA-6: pending approvals past expires_at are cancelled with an audit event.
            cancelled = repo.expire_approvals()
            if cancelled:
                logging.info("stage=expire-approvals cancelled=%d", cancelled)
            # Spec AS-8 (#231): a waiting ERP run whose cart changed no longer blocks its customer.
            if settings.scan_mode == "erp":
                swept = close_changed_cart_runs(
                    engine, reader, now=datetime.now(UTC), limit=settings.page_size
                )
                if swept.closed:
                    logging.info("stage=stale-runs closed=%d", swept.closed)
            # Spec KS-5: may trip active to fallback_fixed_rule; never re-enables.
            run_breaker(engine, runtime, breaker_settings, now=datetime.now(UTC))
            # #132, ADR-0030: resolve held runs every RECONCILE_INTERVAL_MINUTES; never resends.
            if stage is not None:
                stage.maybe_run(datetime.now(UTC))
            # #220, ADR-0041: send what is ready, then propose; bounded per pass (WE-6).
            if worker_runs is not None:
                worker_runs.run_pass(datetime.now(UTC))

        if args.once:
            maintenance()
            scanned, created = scanner.scan_page(now=datetime.now(UTC))
            logging.info("stage=scan status=completed scanned=%d created=%d", scanned, created)
        else:
            run_scheduled_scans(
                scanner,
                stop=stop,
                interval_seconds=settings.interval_seconds,
                maintenance=maintenance,
            )
    finally:
        engine.dispose()
        tel.shutdown()


def build_reconcile_stage(
    repo: RunRepository,
    reconcile: ReconcileSettings,
    stage_settings: StageSettings,
    env: Mapping[str, str],
) -> ReconcileStage:
    """All stage settings are validated at startup (fail closed), before the first scan."""
    client = JsonTwoClient(OdooSettings.from_env(env), timeout=TIMEOUT_SECONDS)
    return ReconcileStage(
        repo,
        reconcile,
        stage_settings,
        CouponLookup(client.call),
        MailpitLookup(mailpit_api_url(env)),
        CouponDeactivator(client).deactivate,
    )


def register_health_gauges(
    heartbeat: Heartbeat, guard: RuntimeGuard, stop: threading.Event
) -> None:
    """Liveness and runtime state: the signals the Grafana alerts watch (#126, #127).

    Every state is exported, 1 for the current one and 0 for the others, so a new sample always
    replaces an old `halted` one. After a stop request the engine database may already be gone:
    the worker then reports the last state it read, not `halted` (OBS-26, #233).
    """

    def runtime_states() -> list[tuple[float, dict[str, str]]]:
        current = guard.state() if not stop.is_set() else guard.last_read()
        if current is None:
            return []
        return [
            (1 if state is current else 0, {"aorte.runtime_state": state.value})
            for state in RuntimeState
        ]

    telemetry.observable_gauge(
        "aorte.worker.last_scan_age",
        "s",
        "Seconds since the worker last finished a scan page",
        lambda: [(heartbeat.age_seconds(), {})],
    )
    telemetry.observable_gauge(
        "aorte.runtime.state",
        "1",
        "1 for the current runtime state, 0 for the others (unreadable counts as halted, KS-6)",
        runtime_states,
    )


def register_run_gauges(repo: RunRepository, reconcile: ReconcileSettings) -> None:
    """Runs by state and held effects, read when metrics are exported (OBS-8 labels)."""
    telemetry.observable_gauge(
        "aorte.runs",
        "{run}",
        "Runs per state",
        lambda: [(total, {"aorte.state": state}) for state, total in repo.state_counts().items()],
    )
    telemetry.observable_gauge(
        "aorte.execution.held",
        "{effect}",
        "Held effects on executing runs: unknown, or started past the stale limit (ADR-0030)",
        lambda: [
            (repo.held_effect_count(stale_before=reconcile.stale_before(datetime.now(UTC))), {})
        ],
    )


if __name__ == "__main__":
    main()
