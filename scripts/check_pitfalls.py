"""The register of recurring mistakes is complete and safe to publish (#257, CI-14).

Each row of docs/pitfalls.md needs a unique ID, an issue as evidence, a root cause and a guard
that exists: a named test, or `rule: <file>` for something no test can see. The file is public,
so text shaped like a secret, an account or resource ID, or an address is refused. The check
cannot recognize a person's name or a hint about an open weakness: that stays a review step.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTER = "docs/pitfalls.md"
COLUMNS = 5  # ID, class, evidence, root cause, guard
TEST = re.compile(r"`(tests/[\w/]+\.py)::(test_\w+)`")
RULE = re.compile(r"`rule: ([\w./-]+)`")
ISSUES = re.compile(r"#\d+(?:, #\d+)*")

NOT_PUBLIC = {
    "an email address": re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    "an IP address": re.compile(
        r"\b\d{1,3}(?:\.\d{1,3}){3}\b|\b(?:[0-9a-f]{1,4}:){3,}[0-9a-f:]*", re.I
    ),
    "a cloud account ID": re.compile(r"\b\d{12}\b"),
    "a cloud resource ID": re.compile(
        r"\barn:aws|\b(?:i|vpc|sg|subnet|vol|eni|ami)-[0-9a-f]{8,}\b"
    ),
    "a host name": re.compile(r"\b[\w-]+(?:\.[\w-]+)*\.(?:com|net|org|io|dev|cloud)\b", re.I),
    "a URL": re.compile(r"\bhttps?://", re.I),
    "a key or token": re.compile(
        r"\b(?:sk|pk|ghp|gho|ghs|github_pat|glc|glsa|xox[abp])[-_][\w-]{8,}|\bA[KS]IA[0-9A-Z]{12,}"
        r"|\b(?=\w*\d)(?=\w*[a-zA-Z])[0-9A-Za-z]{24,}\b"
    ),
}


def rows(text: str) -> list[tuple[int, list[str]]]:
    return [
        (number, [cell.strip() for cell in line.strip().strip("|").split("|")])
        for number, line in enumerate(text.splitlines(), start=1)
        if line.startswith("| P-")
    ]


def _guard_errors(guard: str, root: Path) -> list[str]:
    errors = []
    items = [item.strip() for item in guard.split(";")]
    for item in items:
        if test := TEST.fullmatch(item):
            path = root / test[1]
            defined = path.is_file() and re.search(
                rf"^(?:async )?def {test[2]}\(", path.read_text(encoding="utf-8"), re.MULTILINE
            )
            if not defined:
                errors.append(f"guard does not exist: {item}")
        elif rule := RULE.fullmatch(item):
            if not (root / rule[1]).is_file():
                errors.append(f"rule file does not exist: {item}")
        else:
            errors.append(f"guard must be a test or a rule file: {item or 'empty'}")
    return errors


def check(text: str, root: Path = ROOT) -> list[str]:
    errors = []
    seen: set[str] = set()
    found = rows(text)
    if not found:
        errors.append(f"{REGISTER}: no rows")
    for number, cells in found:
        where = f"{REGISTER}:{number}"
        if len(cells) != COLUMNS or not all(cells):
            errors.append(f"{where}: a row needs {COLUMNS} filled cells")
            continue
        name, _, evidence, _, guard = cells
        if name in seen:
            errors.append(f"{where}: {name} is used twice")
        seen.add(name)
        if not ISSUES.fullmatch(evidence):
            errors.append(f"{where}: evidence must be issue numbers, such as #12, #34")
        errors += [f"{where}: {error}" for error in _guard_errors(guard, root)]
    for number, line in enumerate(text.splitlines(), start=1):
        for what, pattern in NOT_PUBLIC.items():
            if pattern.search(line):
                # The value itself is not printed: the CI log is public too.
                errors.append(f"{REGISTER}:{number}: looks like {what}; this file is public")
    return errors


def main() -> int:
    errors = check((ROOT / REGISTER).read_text(encoding="utf-8"))
    if errors:
        print("\n".join(errors))
        return 1
    print("pitfalls: every row has evidence and a guard, and no identifier")
    return 0


if __name__ == "__main__":
    sys.exit(main())
