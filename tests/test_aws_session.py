"""#251, ADR-0042: the AWS session flow, its workflow and its role (SES-1..SES-6). Hermetic."""

from __future__ import annotations

import argparse
import re
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import hcl2
import pytest
import yaml  # type: ignore[import-untyped]

from scripts import aws_session
from scripts.aws_mvp import EXEC_MODULES, Aws, OpsError, _validated_exec

ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / ".github" / "workflows" / "aws-session.yml").read_text(encoding="utf-8")
JOB = yaml.safe_load(TEXT)["jobs"]["session"]
STEPS: list[dict[str, Any]] = JOB["steps"]
NAMES = [step.get("name", step.get("uses", "")) for step in STEPS]


def step(name: str) -> dict[str, Any]:
    return STEPS[NAMES.index(name)]


# ---------------------------------------------------------------- workflow


def test_only_a_person_starts_it_from_main_in_the_protected_environment() -> None:
    triggers = yaml.safe_load(TEXT)[True]  # YAML 1.1 reads the key `on` as True
    assert list(triggers) == ["workflow_dispatch"]
    assert JOB["if"] == "github.ref == 'refs/heads/main'"
    assert JOB["environment"] == "aws-session"
    assert yaml.safe_load(TEXT)["permissions"] == {"contents": "read"}


def test_the_host_is_always_stopped_last() -> None:
    assert NAMES[-1] == "Stop the host"
    stop = STEPS[-1]
    assert stop["if"] == "always()"
    assert "shutdown --apply --no-inventory" in stop["run"]
    renew = step("Renew the AWS credentials")
    assert renew["if"] == "always()" and renew["continue-on-error"] is True
    limits = sum(s.get("timeout-minutes", 0) for s in STEPS)
    assert limits + 15 <= JOB["timeout-minutes"]


def test_stop_flow_starts_nothing() -> None:
    for name in ("Check the contact hours", "Start the host", "Run the checks"):
        assert step(name)["if"] == "inputs.flow != 'stop'"


def test_nothing_private_can_print() -> None:
    assert NAMES[0].startswith("Mask the AWS account ID")
    assert "::add-mask::" in STEPS[0]["run"]
    assert NAMES.index("Mask the instance ID") < NAMES.index("Start the host")
    code = "\n".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("#"))
    assert "${{ vars." not in code
    assert "upload-artifact" not in code
    assert not re.search(r"(?<![\w.])\d{12}(?![\w.])", TEXT)
    for item in STEPS:  # no expression inside a shell script (script injection)
        assert "${{" not in item.get("run", "")


def test_actions_are_pinned_to_a_commit() -> None:
    for item in STEPS:
        if "uses" in item:
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", item["uses"])


# ---------------------------------------------------------------- role


def _documents() -> dict[str, Any]:
    options = hcl2.SerializationOptions(strip_string_quotes=True, with_comments=False)
    with (ROOT / "deploy/terraform/bootstrap/main.tf").open(encoding="utf-8") as handle:
        loaded = hcl2.load(handle, serialization_options=options)
    return {k: v for block in loaded["data"] for k, v in block["aws_iam_policy_document"].items()}


def test_session_role_is_limited_to_this_project() -> None:
    documents = _documents()
    (trust,) = documents["session_trust"]["statement"]
    subject = next(c for c in trust["condition"] if c["variable"].endswith(":sub"))
    assert subject["values"][0].endswith(":environment:${var.session_environment}")
    statements = {s["sid"]: s for s in documents["session"]["statement"]}
    actions = sorted(a for s in statements.values() for a in s["actions"])
    assert actions == [
        "ec2:DescribeInstances",
        "ec2:DescribeSecurityGroupRules",
        "ec2:StartInstances",
        "ec2:StopInstances",
        "ecs:DescribeContainerInstances",
        "ecs:DescribeServices",
        "ecs:ListContainerInstances",
        "ssm:GetCommandInvocation",
        "ssm:SendCommand",
        "ssm:SendCommand",
    ]
    for sid in ("StartStopOwnInstance", "CommandsOnOwnInstance"):
        (condition,) = statements[sid]["condition"]
        assert condition["variable"].endswith("esourceTag/Project")
        assert condition["values"] == ["${local.mvp}"]
    assert [sid for sid, s in statements.items() if s["resources"] == ["*"]] == ["ReadState"]


# ---------------------------------------------------------------- flow


class FakeSession(aws_session.Session):
    def __init__(self, worker_output: dict[str, str], fail: str = "") -> None:
        super().__init__(Aws(apply=True), "abc")
        self.calls: list[str] = []
        self.worker_output = worker_output
        self.fail = fail

    def execute(self, *argv: str, env: dict[str, str] | None = None) -> tuple[bool, str]:
        mode = (env or {}).get("WORKER_RUNS", "")
        name = argv[0].rsplit(".", 1)[-1]
        label = f"{name} {mode or argv[-1]}" if len(argv) > 1 else name
        self.calls.append(label)
        items = [f"{k}={v}" for k, v in (env or {}).items()]
        _validated_exec(argparse.Namespace(argv=["python", "-m", *argv], env=items))
        return label != self.fail, self.worker_output.get(mode, "")


def line(sent: int, proposed: int, failed: int = 0) -> str:
    return (
        f"INFO stage=worker-runs interrupted=0 sent={sent} proposed={proposed} "
        f"waiting=0 failed={failed} reasons="
    )


GOOD = {"propose": line(0, 2), "execute": line(2, 0)}


def test_smoke_flow_touches_no_cart() -> None:
    session = FakeSession(GOOD)
    assert aws_session.run_flow(session, "smoke", lambda: 0)
    assert session.calls == []


def test_a_failed_smoke_ends_the_session() -> None:
    session = FakeSession(GOOD)
    assert not aws_session.run_flow(session, "execute", lambda: 1)
    assert session.calls == []


def test_execute_flow_order_and_consent_is_revoked() -> None:
    session = FakeSession(GOOD)
    assert aws_session.run_flow(session, "execute", lambda: 0)
    assert session.calls == [
        "ingest_policies",
        "erp_session_carts grant",
        "full_stack_worker off",
        "full_stack_worker propose",
        "full_stack_worker execute",
        "reconcile_cli",
        "erp_session_carts revoke",
    ]


@pytest.mark.parametrize(
    "output",
    [
        {"propose": line(0, 0)},
        {"propose": line(1, 2)},
        {"propose": line(0, 1, failed=1)},  # one of the two session carts has no offer
        {"propose": ""},
    ],
)
def test_a_bad_propose_pass_never_reaches_the_send(output: dict[str, str]) -> None:
    session = FakeSession(output)
    assert not aws_session.run_flow(session, "execute", lambda: 0)
    assert "full_stack_worker execute" not in session.calls
    assert session.calls[-1] == "erp_session_carts revoke"


def test_propose_flow_never_sends() -> None:
    session = FakeSession(GOOD)
    assert aws_session.run_flow(session, "propose", lambda: 0)
    assert "full_stack_worker execute" not in session.calls


def test_execute_only_inside_the_contact_hours() -> None:
    def at(hour: int) -> datetime:
        return datetime(2026, 12, 22, hour, 0, tzinfo=UTC)

    aws_session.check_hours("execute", at(7))  # 10:00 in Riyadh
    aws_session.check_hours("execute", at(15))
    for hour in (6, 16, 17):  # 09:00, 19:00 (too close to the end), 20:00
        with pytest.raises(OpsError, match="Asia/Riyadh"):
            aws_session.check_hours("execute", at(hour))
        aws_session.check_hours("propose", at(hour))


def test_settings_are_valid_for_the_worker() -> None:
    from engine.contact_rules import ContactRules
    from engine.policy import GateConfig, ladder_percent
    from engine.proposal import ProposalSettings
    from engine.worker_runs import WorkerRunSettings

    env = {**aws_session.SETTINGS, "WORKER_RUNS": "execute"}
    settings = WorkerRunSettings.from_env(env)
    assert settings is not None and settings.send
    assert ProposalSettings.from_env(env).erp_enabled
    gate = GateConfig.from_env(env)
    offers = [
        ladder_percent(gate, Decimal(750 * n), Decimal(500 * n), "Furniture / Office")
        for n in (1, 2)
    ]
    assert offers == [10, 15]  # the first is sent unattended, the second waits for a person
    assert offers[0] <= gate.auto_max_percent < offers[1]
    ContactRules.from_env(env)
    assert "scripts.erp_session_carts" in EXEC_MODULES


def test_the_pass_line_matches_the_worker_log() -> None:
    source = (ROOT / "src/engine/worker_runs.py").read_text(encoding="utf-8")
    template = re.search(r'"(stage=worker-runs [^"]+)"', source)
    assert template is not None
    found = aws_session.PASS_LINE.search(template.group(1) % (0, 2, 1, 0, 0, ""))
    assert found is not None and found.groups() == ("2", "1")


def test_summary_holds_only_names_and_results(tmp_path: Path) -> None:
    path = tmp_path / "summary.md"
    aws_session.write_summary(str(path), "smoke", [("smoke", True), ("scan", False)])
    assert "| smoke | pass |" in path.read_text() and "| scan | FAIL |" in path.read_text()


def test_the_address_comes_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("AWS_MVP_URL", raising=False)
    assert aws_session.main(["run", "--flow", "smoke", "--session", "abc"]) == 1
    assert "AWS_MVP_URL is not set" in capsys.readouterr().err
