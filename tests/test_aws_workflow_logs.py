"""P-04: every workflow that signs in to AWS keeps private values out of the public log.

`test_deploy_workflow.py` checks the deploy in detail. This file holds the shared rules, so a new
workflow gets them without a new test.
"""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
SIGN_IN = "aws-actions/configure-aws-credentials@"


def _aws_jobs() -> list[Any]:
    jobs = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for name, job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].items():
            steps = job.get("steps", [])
            if any(str(step.get("uses", "")).startswith(SIGN_IN) for step in steps):
                jobs.append(pytest.param(steps, id=f"{path.stem}-{name}"))
    return jobs


JOBS = _aws_jobs()


def test_the_aws_jobs_are_found() -> None:
    assert len(JOBS) >= 3


@pytest.mark.parametrize("steps", JOBS)
def test_the_account_id_is_masked_before_anything_else(steps: list[dict[str, Any]]) -> None:
    assert "::add-mask::" in steps[0].get("run", "")
    for step in steps:
        if str(step.get("uses", "")).startswith(SIGN_IN):
            assert step["with"]["mask-aws-account-id"] is True


@pytest.mark.parametrize("path", sorted(WORKFLOWS.glob("*.yml")), ids=lambda p: p.stem)
def test_no_workflow_prints_a_variable_or_an_account_id(path: Path) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    code = "\n".join(line for line in lines if not line.lstrip().startswith("#"))
    assert "vars." not in code
    assert not re.search(r"(?<![\w.])\d{12}(?![\w.])", code)
