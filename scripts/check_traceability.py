import os
import re
import subprocess

# The same types as the commit subjects; the owner's naming rule of 2026-12-17.
BRANCH_TYPES = (
    "feat",
    "fix",
    "docs",
    "chore",
    "refactor",
    "test",
    "ci",
    "infra",
    "ops",
    "eval",
    "spike",
)
BRANCH = re.compile(rf"(?:{'|'.join(BRANCH_TYPES)})/(\d+)-[a-z0-9][a-z0-9.-]*")


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def main() -> int:
    branch = os.environ.get("GIT_BRANCH") or git("branch", "--show-current")
    if branch in {"main", ""}:
        print("Branch traceability check skipped on main or detached checkout.")
        return 0

    match = BRANCH.fullmatch(branch)
    if not match:
        print(f"Branch must be named <type>/<issue-number>-short-slug: {branch}")
        print(f"Types: {', '.join(BRANCH_TYPES)}")
        return 1
    issue_number = match.group(1)

    base_ref = os.environ.get("BASE_REF", "origin/main")
    try:
        messages = git("log", "--format=%B%x00", f"{base_ref}..HEAD").split("\x00")
    except subprocess.CalledProcessError:
        print(f"Cannot compare HEAD with base {base_ref}; fetch the base branch first.")
        return 1

    commits = [message.strip() for message in messages if message.strip()]
    refs_pattern = re.compile(rf"(?im)^Refs #{issue_number}\s*$")
    missing_refs = [
        message.splitlines()[0] for message in commits if not refs_pattern.search(message)
    ]
    if missing_refs:
        print(f"Every commit must include 'Refs #{issue_number}' in its message body:")
        print("\n".join(f"- {subject}" for subject in missing_refs))
        return 1

    if os.environ.get("CI_PULL_REQUEST") == "1":
        body = os.environ.get("PR_BODY", "")
        if not re.search(rf"(?im)^Closes #{issue_number}\b", body):
            print(f"Pull request body must include 'Closes #{issue_number}'.")
            return 1

    print(f"Traceability checks passed for issue #{issue_number}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
