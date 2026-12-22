"""CI-14 (#257): the register of recurring mistakes is complete and safe to publish."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.check_pitfalls import REGISTER, ROOT, check  # noqa: E402

GUARD = "`tests/test_check_pitfalls.py::test_current_register_passes`"


def row(evidence: str = "#1", cause: str = "It was not checked", guard: str = GUARD) -> str:
    return f"| P-01 | A mistake | {evidence} | {cause} | {guard} |\n"


def test_current_register_passes() -> None:
    assert check((ROOT / REGISTER).read_text(encoding="utf-8")) == []


def test_a_complete_row_passes() -> None:
    assert check(row()) == []
    assert check(row(guard="`rule: AGENTS.md`")) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", "no rows"),
        (row() + row(), "used twice"),
        (row(cause=""), "filled cells"),
        (row(evidence="seen in chat"), "issue numbers"),
        (row(guard="be careful"), "must be a test or a rule file"),
        (row(guard="`tests/test_check_pitfalls.py::test_gone`"), "guard does not exist"),
        (row(guard="`rule: docs/gone.md`"), "rule file does not exist"),
    ],
)
def test_an_incomplete_row_is_refused(text: str, expected: str) -> None:
    assert any(expected in error for error in check(text))


@pytest.mark.parametrize(
    ("value", "what"),
    [
        ("person@example.test", "an email address"),
        ("192.0.2.10", "an IP address"),
        ("2001:db8:0:1::5", "an IP address"),
        ("1234" + "56789012", "a cloud account ID"),
        ("i-0" + "abc1234def567890", "a cloud resource ID"),
        ("shop.example.com", "a host name"),
        ("https://localhost/x", "a URL"),
        ("sk-" + "synthetic-example", "a key or token"),
        ("a1B2c3D4" * 4, "a key or token"),
    ],
)
def test_an_identifier_is_refused_and_not_printed(value: str, what: str) -> None:
    errors = check(row(cause=f"It used {value} there"))
    assert any(what in error for error in errors)
    assert not any(value in error for error in errors)
