"""The README states no deployment status that can expire (#213, CI-9).

"Not deployed yet" or "last checked live on ..." is true until the next deploy, and then wrong
with no diff to review. The README may state only dated facts that stay true, such as "the
session of 2026-11-28 ran commit a6854ac". The current state is in docs/STATUS.md.

The check reads one line at a time and looks for a deployment word and an expiring word in the
same sentence. It does not judge whether a dated fact is correct.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

README = Path("README.md")
SUBJECT = re.compile(
    r"\b(deploy(?:s|ed|ment|ments)?|aws stack|live stack|production|rolled out|live check(?:ed)?"
    r"|checked live)\b",
    re.IGNORECASE,
)
EXPIRING = re.compile(
    r"\b(yet|currently|at present|right now|now|today|as of (?:now|today)|still|"
    r"last|latest|most recent(?:ly)?|up to date|so far)\b",
    re.IGNORECASE,
)
CODE_OR_LINK = re.compile(r"`[^`]*`|\]\([^)]*\)")
SENTENCE = re.compile(r"(?<=[.;!?])\s+|\s\|\s")


def check(lines: list[str]) -> list[str]:
    errors = []
    for number, line in enumerate(lines, 1):
        if line.lstrip().startswith("<!--"):
            continue
        for sentence in SENTENCE.split(CODE_OR_LINK.sub(" ", line)):
            if SUBJECT.search(sentence) and EXPIRING.search(sentence):
                errors.append(f"{README}:{number}: deployment claim can expire: {sentence.strip()}")
    return errors


def main() -> int:
    errors = check(README.read_text(encoding="utf-8").splitlines())
    for error in errors:
        print(error)
    if errors:
        print("State a dated fact that stays true, or put the current state in docs/STATUS.md.")
        return 1
    print("readme claims: no expiring deployment claim")
    return 0


if __name__ == "__main__":
    sys.exit(main())
