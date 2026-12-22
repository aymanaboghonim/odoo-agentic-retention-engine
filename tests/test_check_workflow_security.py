"""CI-15 (#282): each rule for workflows fails on a bad one, and the real workflows pass."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.check_workflow_security import check, check_workflow

REPO = Path(__file__).resolve().parents[1]
SHA = "a" * 40
GOOD = f"""
on:
  workflow_dispatch:
permissions:
  contents: read
jobs:
  deploy:
    if: github.ref == 'refs/heads/main'
    runs-on: ubuntu-24.04
    environment: demo
    timeout-minutes: 5
    permissions:
      contents: read
      id-token: write
    services:
      db:
        image: postgres:15@sha256:{"b" * 64}
    steps:
      - uses: actions/checkout@{SHA}
        with:
          persist-credentials: false
      - env:
          TOKEN: ${{{{ secrets.TOKEN }}}}
          REASON: ${{{{ inputs.reason }}}}
        run: ./deploy.sh "${{{{ github.sha }}}}"
"""


def test_a_careful_workflow_passes() -> None:
    assert check_workflow(GOOD) == []


def test_the_workflows_of_this_repository_pass() -> None:
    assert check(REPO / ".github" / "workflows") == []


def test_an_empty_folder_is_not_a_pass(tmp_path: Path) -> None:
    assert check(tmp_path)


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("  workflow_dispatch:", "  pull_request_target:", "trigger pull_request_target"),
        ("on:\n  workflow_dispatch:", "on: [push, issue_comment]", "trigger issue_comment"),
        ("permissions:\n  contents: read\njobs", "jobs", "needs top-level permissions"),
        ("permissions:\n  contents: read\njobs", "permissions: write-all\njobs", "may not write"),
        ("  workflow_dispatch:", "  pull_request:", "that pull requests start"),
        ("    environment: demo\n", "", "needs an environment"),
        ("    if: github.ref == 'refs/heads/main'\n", "", "needs an environment"),
        ("'refs/heads/main'", "'refs/heads/main' || true", "needs an environment"),
        ("    timeout-minutes: 5\n", "", "needs timeout-minutes"),
        ("ubuntu-24.04", "[self-hosted, linux]", "self-hosted"),
        (f"checkout@{SHA}", "checkout@v6", "not pinned to a commit"),
        (f"@sha256:{'b' * 64}", "", "not pinned by digest"),
        ("persist-credentials: false", "fetch-depth: 0", "persist-credentials"),
        ("github.sha", "inputs.reason", "pass inputs.reason"),
        ("github.sha", "github.event.pull_request.title", "through env"),
        ("github.sha", "secrets.TOKEN", "through env"),
        ("jobs:", "env:\n  T: ${{ secrets.TOKEN }}\njobs:", "reaches every job"),
        ("    services:", "    secrets: inherit\n    services:", "secrets: inherit"),
    ],
)
def test_each_rule_fails_on_a_bad_workflow(old: str, new: str, expected: str) -> None:
    assert GOOD.count(old) == 1, old
    errors = check_workflow(GOOD.replace(old, new))
    assert any(expected in error for error in errors), errors


def test_a_secret_alone_needs_the_environment() -> None:
    text = GOOD.replace("      id-token: write\n", "").replace("    environment: demo\n", "")
    assert any("needs an environment" in error for error in check_workflow(text))
