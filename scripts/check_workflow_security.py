"""Security rules for every GitHub Actions workflow (#282, CI-15 in docs/specs/ci.md).

The repository is public: anyone can read a workflow and open a pull request. The tests of one
workflow cannot see a new one, so these rules read every file in `.github/workflows/`. A rule has
no exception list. A workflow that needs an exception changes this file, in a reviewed PR.

What a file cannot show (the reviewers and branch rule of an environment) is not checked here.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

# These run with secrets or write access on content that a stranger can send.
REFUSED_TRIGGERS = frozenset(
    {"pull_request_target", "workflow_run", "issue_comment", "issues", "discussion_comment"}
)
MAIN_ONLY = "github.ref == 'refs/heads/main'"
PINNED_ACTION = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")
PINNED_IMAGE = re.compile(r"@sha256:[0-9a-f]{64}$")
EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
# Values that no outsider and no form field can choose. Everything else goes through `env:`.
SAFE_IN_SCRIPT = re.compile(r"^(github\.(sha|run_id|run_number)|steps\.[\w-]+\.outputs\.[\w-]+)$")
SECRET = re.compile(r"\bsecrets\b(?!\.GITHUB_TOKEN\b)")


def _triggers(workflow: dict[Any, Any]) -> set[str]:
    on = workflow.get("on", workflow.get(True))  # YAML 1.1 reads the key `on` as True
    return {on} if isinstance(on, str) else set(on or ())


def _writes(permissions: Any) -> set[str]:
    if isinstance(permissions, str):
        return {"all"} if permissions != "read-all" else set()
    return {name for name, access in (permissions or {}).items() if access == "write"}


def _uses_secret(node: Any) -> bool:
    if isinstance(node, dict):
        return any(_uses_secret(value) for value in node.values())
    if isinstance(node, list):
        return any(_uses_secret(value) for value in node)
    return isinstance(node, str) and any(SECRET.search(e) for e in EXPRESSION.findall(node))


def _check_step(step: dict[str, Any], writes: set[str]) -> Iterator[str]:
    uses = str(step.get("uses", ""))
    settings = step.get("with") or {}
    if uses.startswith("docker://"):
        if not PINNED_IMAGE.search(uses):
            yield f"image {uses} is not pinned by digest"
    elif uses and not uses.startswith("./") and not PINNED_ACTION.match(uses):
        yield f"action {uses} is not pinned to a commit"
    if (
        uses.startswith("actions/checkout@")
        and "contents" not in writes
        and settings.get("persist-credentials") is not False
    ):
        yield "checkout must set persist-credentials: false in a job that does not push"
    for script in (step.get("run"), settings.get("script")):
        for expression in EXPRESSION.findall(str(script or "")):
            if not SAFE_IN_SCRIPT.match(expression.strip()):
                yield f"pass {expression.strip()} to the script through env, not inside its text"


def _check_job(job: dict[str, Any], inherited: Any, triggers: set[str]) -> Iterator[str]:
    writes = _writes(job.get("permissions", inherited))
    if "all" in writes:
        yield "write-all is not allowed; name each permission"
    if job.get("secrets") == "inherit":
        yield "secrets: inherit is not allowed; name each secret"
    if "timeout-minutes" not in job and "uses" not in job:
        yield "needs timeout-minutes"

    trusted = {"environment", "main"}
    if not job.get("environment"):
        trusted.discard("environment")
    if job.get("if") != MAIN_ONLY:
        trusted.discard("main")
    if ("id-token" in writes or _uses_secret(job)) and trusted != {"environment", "main"}:
        yield f"uses secrets or OIDC, so it needs an environment and exactly `if: {MAIN_ONLY}`"
    if writes and "pull_request" in triggers:
        yield "may not have write permissions in a workflow that pull requests start"
    if "self-hosted" in str(job.get("runs-on", "")):
        yield "may not use a self-hosted runner in a public repository"

    images = [job.get("container"), *(job.get("services") or {}).values()]
    for image in images:
        name = image.get("image", "") if isinstance(image, dict) else image
        if name and not PINNED_IMAGE.search(str(name)):
            yield f"image {name} is not pinned by digest"
    uses = str(job.get("uses", ""))
    if uses and not uses.startswith("./") and not PINNED_ACTION.match(uses):
        yield f"workflow {uses} is not pinned to a commit"
    for step in job.get("steps") or []:
        yield from _check_step(step, writes)


def check_workflow(text: str) -> list[str]:
    workflow = yaml.safe_load(text)
    if not isinstance(workflow, dict):
        return ["is not a workflow"]
    triggers = _triggers(workflow)
    errors = [f"trigger {name} is not allowed" for name in sorted(triggers & REFUSED_TRIGGERS)]
    if "permissions" not in workflow:
        errors.append("needs top-level permissions; the default can be write")
    elif _writes(workflow["permissions"]):
        errors.append("top-level permissions may not write; give the write to the job")
    if _uses_secret(workflow.get("env")):
        errors.append("a secret in the top-level env reaches every job")
    for name, job in (workflow.get("jobs") or {}).items():
        found = _check_job(job, workflow.get("permissions"), triggers)
        errors += [f"job {name}: {error}" for error in found]
    return errors


def check(folder: Path) -> list[str]:
    files = sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")])
    if not files:
        return [f"{folder}: no workflow found"]
    return [
        f"{path.name}: {error}"
        for path in files
        for error in check_workflow(path.read_text(encoding="utf-8"))
    ]


def main() -> int:
    errors = check(Path(".github/workflows"))
    for error in errors:
        print(f"workflow security: {error}")
    if not errors:
        print("workflow security: every workflow follows the rules")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
