"""CI-10 (#213): Mermaid diagrams pin their layout, have a key, and stay small."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.check_diagrams import (  # noqa: E402
    MAX_ARROWS,
    MAX_NODES,
    PIN,
    check,
    count_arrows,
    diagram_files,
)

KEY = '    subgraph legend["Key"]\n        k0["Code"] ~~~ k1["Data"]\n    end\n'


def diagram(body: str = 'a["A"] --> b["B"]', pin: str = PIN, key: str = KEY) -> str:
    return f"text\n\n```mermaid\n{pin}flowchart TB\n    {body}\n{key}```\n"


def test_current_diagrams_pass() -> None:
    for path in diagram_files():
        assert check(path.read_text(encoding="utf-8"), path.name) == []


def test_the_repository_has_diagrams_to_check() -> None:
    assert sum(p.read_text(encoding="utf-8").count("```mermaid") for p in diagram_files()) >= 8


def test_a_good_diagram_passes() -> None:
    assert check(diagram(), "x.md") == []


@pytest.mark.parametrize(
    ("line", "arrows"),
    [
        ("a --> b", 1),
        ("a --> b --> c", 2),
        ('a -- "x --> y" --> b', 1),
        ("a & b & c --> d & e", 6),
        ('a & b -- "SQL" --> c', 2),
        ("a ~~~ b", 0),
    ],
)
def test_every_drawn_arrow_counts(line: str, arrows: int) -> None:
    assert count_arrows(line) == arrows


@pytest.mark.parametrize(
    "text",
    [
        diagram(pin=""),
        diagram(pin=PIN.replace("dagre", "elk")),
        diagram(key=""),
        diagram(body='%%{init: {"flowchart": {}}}%%\n    a["A"] --> b["B"]'),
        diagram(body='a["A"] --> b["B"]\n    linkStyle default stroke:#000'),
        diagram(body="\n    ".join(f'n{i}["N"]' for i in range(MAX_NODES + 1))),
        diagram(body="\n    ".join("a --> b" for _ in range(MAX_ARROWS + 1))),
    ],
)
def test_bad_diagrams_are_refused(text: str) -> None:
    errors = check(text, "x.md")
    assert len(errors) == 1
    assert errors[0].startswith("x.md:3:")
