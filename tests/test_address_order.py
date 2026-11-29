"""#179: the engine image tries IPv6 before IPv4 from its ULA bridge address.

Hermetic: reads deploy/gai.conf and the Dockerfile as text. The behavior itself was
reproduced on a ULA Docker network (F-105) and is checked live in #182.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GAI = (ROOT / "deploy" / "gai.conf").read_text(encoding="utf-8")
DOCKERFILE = (ROOT / "deploy" / "full-stack.Dockerfile").read_text(encoding="utf-8")

# glibc's default label table (gai.conf(5), F-105); a label line replaces all of it.
GLIBC_DEFAULT_LABELS = {
    "::1/128": "0",
    "::/0": "1",
    "2002::/16": "2",
    "::/96": "3",
    "::ffff:0:0/96": "4",
    "fec0::/10": "5",
    "fc00::/7": "6",
    "2001:0::/32": "7",
}


def rows(keyword: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in GAI.splitlines():
        parts = line.split()
        if parts and parts[0] == keyword:
            assert len(parts) == 3, line
            found[parts[1]] = parts[2]
    return found


def test_ula_source_matches_global_ipv6_and_nothing_else_changes() -> None:
    labels = rows("label")
    assert labels["fc00::/7"] == labels["::/0"] == "1"  # ULA source now matches global IPv6
    assert labels["::ffff:0:0/96"] == "4"  # IPv4 keeps its own label
    # Every other default row is repeated unchanged (the file replaces the whole table).
    assert {k: v for k, v in labels.items() if k != "fc00::/7"} == {
        k: v for k, v in GLIBC_DEFAULT_LABELS.items() if k != "fc00::/7"
    }
    # No precedence line: the default precedence table (global IPv6 above IPv4) stays.
    assert rows("precedence") == {}
    assert "reload" not in rows("reload")


def test_engine_image_installs_the_address_order() -> None:
    assert "COPY deploy/gai.conf /etc/gai.conf" in DOCKERFILE
