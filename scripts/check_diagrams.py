"""Every Mermaid diagram pins its layout and stays small enough to scan (#213, CI-10).

Mermaid 11 and 12 have different default layouts (F-110), so an unpinned diagram changes shape
with the viewer. This check is hermetic: it reads the source and cannot measure the rendered
size. How to render and what size to aim for is in the `architecture-diagrams` skill.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ("README.md", "docs/architecture")
PIN = """---
config:
  layout: dagre
  look: classic
  flowchart:
    curve: linear
    wrappingWidth: 260
    nodeSpacing: 20
    rankSpacing: 34
    padding: 8
    diagramPadding: 4
---
"""
MAX_NODES = 14  # without the key boxes
MAX_ARROWS = 12
BLOCK = re.compile(r"^```mermaid\n(.*?)^```", re.DOTALL | re.MULTILINE)
NODE = re.compile(r"\b([A-Za-z]\w*)(?:\(\[|\[\(|\[|\{)\"")
KEY = re.compile(r'subgraph legend\["Key"\].*?\n\s*end\n', re.DOTALL)
LABEL = re.compile(r'"[^"]*"')


def count_arrows(body: str) -> int:
    """Drawn arrows: `a --> b --> c` is 2 and `a & b --> c` is 2."""
    total = 0
    for line in LABEL.sub("", body).splitlines():
        line = re.sub(r"--\s+-{2,}>", "-->", line)
        sides = [len(part.split("&")) for part in re.split(r"-{2,}>", line)]
        total += sum(left * right for left, right in zip(sides, sides[1:], strict=False))
    return total


def check(text: str, name: str) -> list[str]:
    errors = []
    for match in BLOCK.finditer(text):
        block = match.group(1)
        where = f"{name}:{text.count(chr(10), 0, match.start()) + 1}"
        if not block.startswith(PIN):
            errors.append(f"{where}: the diagram must start with the pinned layout")
        if "%%{init" in block:
            errors.append(f"{where}: use the pinned front matter, not %%{{init}}%%")
        if "linkStyle default" in block:
            errors.append(f"{where}: linkStyle default makes the key's hidden links visible")
        if not KEY.search(block):
            errors.append(f"{where}: the diagram needs a Key subgraph named legend")
        body = KEY.sub("", block)
        subgraphs = set(re.findall(r"subgraph (\w+)\[", body))
        nodes = set(NODE.findall(body)) - subgraphs
        if len(nodes) > MAX_NODES:
            errors.append(f"{where}: {len(nodes)} nodes, at most {MAX_NODES}; split the diagram")
        arrows = count_arrows(body)
        if arrows > MAX_ARROWS:
            errors.append(f"{where}: {arrows} arrows, at most {MAX_ARROWS}; split the diagram")
    return errors


def diagram_files(root: Path = ROOT) -> list[Path]:
    paths = []
    for entry in FILES:
        path = root / entry
        paths.extend(sorted(path.rglob("*.md")) if path.is_dir() else [path])
    return paths


def main() -> int:
    errors = []
    for path in diagram_files():
        errors += check(path.read_text(encoding="utf-8"), str(path.relative_to(ROOT)))
    for error in errors:
        print(error)
    if errors:
        return 1
    print("diagrams: layout pinned, key present, size within limits")
    return 0


if __name__ == "__main__":
    sys.exit(main())
