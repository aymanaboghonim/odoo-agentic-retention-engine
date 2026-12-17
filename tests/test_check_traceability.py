"""CI-3 and CI-11: branch names, and one CI run per change."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.check_traceability import BRANCH


@pytest.mark.parametrize(
    ("branch", "issue"),
    [
        ("fix/218-order-numbers-not-phones", "218"),
        ("docs/205-held-out-discipline", "205"),
        ("eval/208-report-9892fde80365", "208"),
        ("218-order-numbers-not-phones", None),
        ("fix/order-numbers", None),
        ("project/218-threads", None),
        ("fix/218", None),
    ],
)
def test_branch_name_has_a_type_and_an_issue(branch: str, issue: str | None) -> None:
    match = BRANCH.fullmatch(branch)
    assert (match.group(1) if match else None) == issue


def test_ci_runs_on_the_pull_request_only() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    triggers = text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert "  pull_request:\n" in triggers
    assert "push:" not in triggers
    assert "cancel-in-progress: true" in text
