"""CI-12, CI-13 (#256): specs, settings and code name the same things."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.check_doc_drift import check, missing_tests, settings_read  # noqa: E402

TESTS = {"tests/test_a.py": {"test_one"}, "tests/test_b.py": {"test_two"}}


def test_the_repository_has_no_drift() -> None:
    assert check() == []


def test_a_missing_or_moved_test_is_reported() -> None:
    text = "`test_one`, `tests/test_a.py::test_one`, `::test_two`, `test_b`, `make ci`\n"
    assert missing_tests(text, TESTS) == []
    text = "ok\n`test_gone` and `tests/test_a.py::test_two`\n"
    assert missing_tests(text, TESTS) == [(2, "test_gone"), (2, "tests/test_a.py::test_two")]


def test_settings_are_found_in_every_way_the_code_reads_them() -> None:
    source = (
        'a = env.get("MY_A", "1")\nb = env["MY_B"]\nc = required(env, "MY_C")\nd = "NOT_READ"\n'
    )
    assert settings_read([source]) == {"MY_A", "MY_B", "MY_C"}


def test_an_undocumented_or_unused_setting_is_reported(tmp_path: Path) -> None:
    for folder in ("docs/specs", "src/engine", "tests"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "src/engine/a.py").write_text('x = env.get("NEW_SETTING")\n', encoding="utf-8")
    (tmp_path / ".env.example").write_text("OLD_SETTING=\n", encoding="utf-8")
    errors = check(tmp_path)
    assert len(errors) == 2
    assert errors[0].startswith("NEW_SETTING: read in src/engine")
    assert "OLD_SETTING is not used" in errors[1]
    (tmp_path / "docs/guide.md").write_text("Set `NEW_SETTING`.\n", encoding="utf-8")
    (tmp_path / "src/engine/a.py").write_text(
        'x = env.get("NEW_SETTING")\ny = env.get("OLD_SETTING")\n', encoding="utf-8"
    )
    assert check(tmp_path) == []
