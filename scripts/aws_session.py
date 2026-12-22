"""One AWS session from GitHub Actions (#251, ADR-0042; spec aws-mvp-deployment.md, SES-*).

`.github/workflows/aws-session.yml` starts the host, calls this script, and always stops the host.

    python -m scripts.aws_session check --flow execute          # before the host starts
    python -m scripts.aws_session run --flow execute --session NAME

Flows: `smoke` runs the live smoke without the operator sign-in (SM-4). `propose` also creates
two synthetic carts and lets the worker propose for them. `execute` then lets it send what the
gate allows (email to Mailpit only). `propose` and `execute` call the model: the cost is bounded
by WORKER_DAILY_MODEL_BUDGET_USD below. The repository is public, so the job summary holds check
names and results only.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import aws_mvp_smoke  # noqa: E402
from scripts.aws_mvp import Aws, OpsError, cmd_exec, log, preflight  # noqa: E402

FLOWS = ("smoke", "propose", "execute")
# The owner's demo values (docs/runbooks/aws-mvp.md, step 11) and the first worker limits
# (docs/specs/worker-execution.md). Not secrets. The ladder's last step is higher than the demo
# value: of the two session carts (USD 750 and 1,500), the first gets an offer that needs no
# person (10%) and the second one that waits for approval (15%).
SETTINGS = {
    "SCAN_MODE": "erp",
    "ERP_SCAN_CHANNEL": "email",
    "CART_MAX_RUNS": "3",
    "PRIVACY_RETENTION_DAYS": "30",
    "CAMPAIGN_COOLDOWN_DAYS": "7",
    "CONTACT_ALLOWED_HOURS": "10-20",
    "GATE_TIMEZONE": "Asia/Riyadh",
    "GATE_CURRENCY": "USD",
    "GATE_DAILY_BUDGET": "450",
    "GATE_CATEGORY_MIN_MARGINS": '{"Furniture / Office":"0.2"}',
    "GATE_AUTO_MAX_PERCENT": "10",
    "GATE_HARD_CAP_PERCENT": "15",
    "GATE_OFFER_LADDER": '{"100":"5","250":"10","1000":"15"}',
    "PROPOSAL_ERP_MODE": "YES",
    "PROPOSAL_BUDGET_USD": "0.50",
    "PROPOSAL_INPUT_TOKEN_LIMIT": "4000",
    "PROPOSAL_OUTPUT_TOKEN_LIMIT": "8192",
    "EXECUTION_ERP_MODE": "YES",
    "EXECUTION_ALLOWLIST_DOMAINS": "example.test",
    "WORKER_MAX_PROPOSALS": "5",
    "WORKER_MAX_SENDS": "5",
    "WORKER_DAILY_MODEL_BUDGET_USD": "0.50",
    "WORKER_INTERRUPTED_MINUTES": "30",
}
PASS_LINE = re.compile(r"stage=worker-runs interrupted=\d+ sent=(\d+) proposed=(\d+) ")


def check_hours(flow: str, now: datetime) -> None:
    """SES-5: outside the contact hours nothing would be sent, so do not start the host."""
    start, end = (int(hour) for hour in SETTINGS["CONTACT_ALLOWED_HOURS"].split("-"))
    hour = now.astimezone(ZoneInfo(SETTINGS["GATE_TIMEZONE"])).hour
    # The host needs time to start, so the last hour is too late.
    if flow == "execute" and not start <= hour < end - 1:
        raise OpsError(
            f"execute runs from {start}:00 to {end - 1}:00 {SETTINGS['GATE_TIMEZONE']} only"
        )


class Session:
    def __init__(self, aws: Aws, name: str) -> None:
        self.aws = aws
        self.name = name
        self.results: list[tuple[str, bool]] = []

    def record(self, step: str, ok: bool) -> bool:
        self.results.append((step, ok))
        log(f"session: {step}: {'pass' if ok else 'FAIL'}")
        return ok

    def execute(self, *argv: str, env: dict[str, str] | None = None) -> tuple[bool, str]:
        output: list[str] = []
        args = argparse.Namespace(
            argv=["python", "-m", *argv],
            env=[f"{key}={value}" for key, value in (env or {}).items()],
            timeout=600,
        )
        try:
            code = cmd_exec(self.aws, args, output=output)
        except OpsError as error:
            log(f"session: {argv[0]} failed: {error}")
            return False, ""
        return code == 0, "\n".join(output)

    def carts(self, action: str) -> bool:
        ok, _ = self.execute(
            "scripts.erp_session_carts",
            "--in-container",
            "--session",
            self.name,
            "--confirmed-synthetic",
            "--consent",
            action,
            env={"PRIVACY_RETENTION_DAYS": SETTINGS["PRIVACY_RETENTION_DAYS"]},
        )
        return ok

    def worker(self, mode: str) -> tuple[bool, int, int]:
        """One worker pass; returns (finished, sent, proposed).

        A run left by an earlier session can fail here (its consent is revoked), so the caller
        checks the counts, not the number of failures. The log shows both.
        """
        ok, output = self.execute(
            "engine.full_stack_worker", "--once", env={**SETTINGS, "WORKER_RUNS": mode}
        )
        if mode == "off":
            return ok, 0, 0
        found = PASS_LINE.search(output)
        if not ok or found is None:
            return False, 0, 0
        return True, int(found.group(1)), int(found.group(2))


def run_flow(session: Session, flow: str, smoke: Callable[[], int]) -> bool:
    if not session.record("smoke without operator sign-in", smoke() == 0) or flow == "smoke":
        return all(ok for _step, ok in session.results)
    try:
        ready = session.record(
            "policies indexed", session.execute("scripts.ingest_policies")[0]
        ) and session.record("synthetic carts and consent", session.carts("grant"))
        if ready and session.record("scan creates the runs", session.worker("off")[0]):
            done, sent, proposed = session.worker("propose")
            ready = session.record(
                "worker proposes for both carts and sends nothing",
                done and proposed >= 2 and sent == 0,
            )
            if ready and flow == "execute":
                done, sent, _proposed = session.worker("execute")
                session.record("worker sends without a person", done and sent > 0)
                session.record("held runs check", session.execute("engine.reconcile_cli")[0])
    finally:
        session.record("consent revoked", session.carts("revoke"))
    return all(ok for _step, ok in session.results)


def write_summary(path: str, flow: str, results: list[tuple[str, bool]]) -> None:
    lines = [f"## AWS session: {flow}", "", "| Check | Result |", "| :-- | :-- |"]
    lines += [f"| {step} | {'pass' if ok else 'FAIL'} |" for step, ok in results]
    lines += ["", "Not checked: operator sign-in (SM-4), Telegram, alerts after the stop.", ""]
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Checks of one AWS session (#251)")
    parser.add_argument("action", choices=["check", "run"])
    parser.add_argument("--flow", choices=FLOWS, required=True)
    parser.add_argument("--session", help="lowercase letters; names this session's customers")
    args = parser.parse_args(argv)
    try:
        check_hours(args.flow, datetime.now(UTC))
        if args.action == "check":
            return 0
        if not re.fullmatch(r"[a-z]{1,30}", args.session or ""):
            raise OpsError("--session must be 1 to 30 lowercase letters")
        # From the environment, not argv: the address must not show in the public log.
        base = os.environ.get("AWS_MVP_URL", "").strip()
        if not base:
            raise OpsError("AWS_MVP_URL is not set")
        aws = Aws(apply=True)
        preflight(aws)
        session = Session(aws, args.session)
        with tempfile.TemporaryDirectory(prefix="aorte-smoke-") as out:
            ok = run_flow(
                session,
                args.flow,
                lambda: aws_mvp_smoke.main(
                    ["--apply", "--without-rbac", "--base-url", base, "--out", out]
                ),
            )
    except OpsError as error:
        print(f"FAILED (session): {error}", file=sys.stderr)
        return 1
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        write_summary(summary, args.flow, session.results)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
