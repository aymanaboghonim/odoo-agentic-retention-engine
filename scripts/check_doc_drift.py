"""Specs, settings and code name the same things (#256, CI-12, CI-13).

CI-12: every test that a spec names exists, and `file.py::test_name` points at the right file.
CI-13: every setting `src/engine/` reads is named in `.env.example` or a document, and every
setting in `.env.example` is still used by code, a script or a deploy file.

The check compares names only. It cannot tell whether a test really proves the invariant, or
whether a sentence about a setting is still true: that needs a review.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPECS = "docs/specs"
ENV_EXAMPLE = ".env.example"
USERS = ("src", "scripts", "deploy", "tests", ".github/workflows")
USER_SUFFIXES = {".py", ".sh", ".yml", ".yaml", ".tf", ".alloy", ".Dockerfile"}

CODE = re.compile(r"`([^`\n]+)`")
TEST_REF = re.compile(r"(?:(tests/[\w/]+\.py))?(?:::)?(test_\w+)")
SETTING = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")
ENV_LINE = re.compile(r"^#? ?([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)=", re.MULTILINE)


def tests_by_file(root: Path) -> dict[str, set[str]]:
    found = {}
    for path in sorted((root / "tests").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {
            node.name
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and node.name.startswith("test_")
        }
        found[path.relative_to(root).as_posix()] = names
    return found


def missing_tests(text: str, tests: dict[str, set[str]]) -> list[tuple[int, str]]:
    """(line, reference) for each named test that does not exist. A bare file name is fine."""
    every = set().union(*tests.values()) if tests else set()
    modules = {Path(name).stem for name in tests}
    missing = []
    for number, line in enumerate(text.splitlines(), start=1):
        for code in CODE.findall(line):
            match = TEST_REF.fullmatch(code)
            if match is None:
                continue
            file, name = match.groups()
            known = tests.get(file, set()) if file else every | modules
            if name not in known:
                missing.append((number, code))
    return missing


def settings_read(sources: Iterable[str]) -> set[str]:
    """Names passed to a `get`, a subscript or a helper call, in the shape of a setting."""
    names: set[str] = set()
    for source in sources:
        for node in ast.walk(ast.parse(source)):
            values: list[ast.expr] = []
            if isinstance(node, ast.Call):
                values = [*node.args]
            elif isinstance(node, ast.Subscript):
                values = [node.slice]
            for value in values:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    if SETTING.fullmatch(value.value):
                        names.add(value.value)
    return names


def check(root: Path = ROOT) -> list[str]:
    errors = []
    tests = tests_by_file(root)
    for spec in sorted((root / SPECS).glob("*.md")):
        for line, name in missing_tests(spec.read_text(encoding="utf-8"), tests):
            errors.append(f"{spec.relative_to(root)}:{line}: no such test: {name}")

    example = (root / ENV_EXAMPLE).read_text(encoding="utf-8")
    documents = [example, *(p.read_text(encoding="utf-8") for p in (root / "docs").rglob("*.md"))]
    documented = {name for text in documents for name in SETTING.findall(text)}
    engine = (p.read_text(encoding="utf-8") for p in sorted((root / "src/engine").glob("*.py")))
    for name in sorted(settings_read(engine) - documented):
        errors.append(f"{name}: read in src/engine but named in no document or {ENV_EXAMPLE}")

    used: set[str] = set()
    for folder in USERS:
        for path in (root / folder).rglob("*"):
            if path.is_file() and path.suffix in USER_SUFFIXES:
                used |= set(SETTING.findall(path.read_text(encoding="utf-8")))
    for name in sorted(set(ENV_LINE.findall(example)) - used):
        errors.append(f"{ENV_EXAMPLE}: {name} is not used by any code, script or deploy file")
    return errors


def main() -> int:
    errors = check()
    if errors:
        print("Documents and code disagree:")
        print("\n".join(f"- {error}" for error in errors))
        return 1
    print("doc drift: named tests exist, settings are documented and used")
    return 0


if __name__ == "__main__":
    sys.exit(main())
