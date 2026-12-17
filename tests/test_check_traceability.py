"""CI-3: branch names carry a change type and the issue number."""

from __future__ import annotations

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
