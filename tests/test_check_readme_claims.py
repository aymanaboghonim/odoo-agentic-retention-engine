"""CI-9 (#213): the README states no deployment status that can expire."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.check_readme_claims import README, check  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def test_current_readme_passes() -> None:
    assert check((REPO / README).read_text(encoding="utf-8").splitlines()) == []


@pytest.mark.parametrize(
    "line",
    [
        "The evaluated version is not deployed yet.",
        "The AWS stack was last checked live on 2026-11-28.",
        "The AWS stack currently runs an older commit.",
        "| Evidence | All gates pass. The latest version is deployed. |",
        "The gates pass; production is up to date.",
        "The stack was checked live most recently in November.",
    ],
)
def test_expiring_deployment_claims_are_refused(line: str) -> None:
    assert len(check([line])) == 1


@pytest.mark.parametrize(
    "line",
    [
        "The session of 2026-11-28 ran commit `a6854ac`, before the evaluated version.",
        "The latest live evaluation passes all five release gates.",
        "A deploy is blocked unless a report for the same fingerprint passes.",
        "A production email provider is planned. It is not built yet.",
        "Run `make deploy-latest now` from [the runbook](docs/deployed-today.md).",
        "The MVP runs on AWS:",
    ],
)
def test_dated_facts_and_other_claims_are_allowed(line: str) -> None:
    assert check([line]) == []


def test_the_error_names_the_line() -> None:
    errors = check(["fine", "It is not deployed yet."])
    assert errors[0].startswith("README.md:2:")
