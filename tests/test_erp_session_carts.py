"""Session carts (#182): refuse a foreign Odoo, write only when confirmed, create once."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts import erp_session_carts as carts

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


class FakeOdoo:
    def __init__(self, *, marker: str = "q12-fixture-eligible@example.test") -> None:
        self.marker = marker
        self.rows: dict[str, list[dict[str, object]]] = {"res.partner": [], "sale.order": []}
        self.creates: list[tuple[str, dict[str, object]]] = []

    def call(self, model: str, method: str, params: dict[str, object]) -> object:
        if method == "create":
            values = params["vals_list"][0]  # type: ignore[index]
            self.creates.append((model, values))
            self.rows[model].append({"id": 100 + len(self.creates), **values})
            return [100 + len(self.creates)]
        assert method == "search_read"
        if model == "product.product":
            return [
                {
                    "id": 7,
                    "list_price": 750.0,
                    "standard_price": 500.0,
                    "categ_id": [3, "Furniture / Office"],
                }
            ]
        if model == "website":
            return [{"id": 1, "name": "Shop"}]
        field, _, value = params["domain"][0]  # type: ignore[index]
        if value == "q12-fixture-eligible":
            return [{"id": 40, "email": self.marker}] if self.marker else []
        return [row for row in self.rows[model] if row.get(field) == value]


def test_preflight_writes_nothing() -> None:
    odoo = FakeOdoo()
    assert carts.run(odoo, confirmed_synthetic=False) == {}
    assert odoo.creates == []


@pytest.mark.parametrize("marker", ["", "someone@shop.example"])
def test_refuses_an_odoo_without_our_fixtures(marker: str) -> None:
    odoo = FakeOdoo(marker=marker)
    with pytest.raises(ValueError, match="does not hold the synthetic fixtures"):
        carts.run(odoo, confirmed_synthetic=True)
    assert odoo.creates == []


def test_creates_two_old_synthetic_carts_once() -> None:
    odoo = FakeOdoo()
    first = carts.run(odoo, confirmed_synthetic=True, now=lambda: NOW)
    assert set(first) == set(carts.KEYS)
    partners = [v for m, v in odoo.creates if m == "res.partner"]
    orders = [v for m, v in odoo.creates if m == "sale.order"]
    assert all(str(p["email"]).endswith("@example.test") for p in partners)
    assert {o["date_order"] for o in orders} == {"2026-11-24 09:00:00"}
    assert len({o["partner_id"] for o in orders}) == 2
    count = len(odoo.creates)
    assert carts.run(odoo, confirmed_synthetic=True, now=lambda: NOW) == first
    assert len(odoo.creates) == count


@pytest.mark.parametrize("url", ["http://odoo:8069", "https://shop.example", "http://10.0.0.5"])
def test_only_a_loopback_url(url: str, tmp_path: Path) -> None:
    key = tmp_path / "key"
    key.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="loopback"):
        carts.main(["--url", url, "--api-key-file", str(key)])


def test_a_session_gets_its_own_customers() -> None:
    odoo = FakeOdoo()
    first = carts.run(odoo, confirmed_synthetic=True, keys=carts.session_keys("abc"))
    second = carts.run(odoo, confirmed_synthetic=True, keys=carts.session_keys("abd"))
    assert set(first) == {"abc-one", "abc-two"}
    lines = [v["order_line"][0][2] for m, v in odoo.creates if m == "sale.order"]  # type: ignore[index]
    assert [item["product_uom_qty"] for item in lines] == [1, 2, 1, 2]
    assert not set(first.values()) & set(second.values())
    for bad in ("", "abc1", "a b", "ABC", "a" * 31):
        with pytest.raises(ValueError, match="lowercase"):
            carts.session_keys(bad)


def test_in_container_refuses_another_odoo(monkeypatch: pytest.MonkeyPatch) -> None:
    args = ["--in-container", "--session", "abc", "--confirmed-synthetic"]
    monkeypatch.delenv("FULL_STACK_SYNTHETIC_ISOLATED", raising=False)
    with pytest.raises(ValueError, match="FULL_STACK_SYNTHETIC_ISOLATED"):
        carts.main(args)
    monkeypatch.setenv("FULL_STACK_SYNTHETIC_ISOLATED", "YES")
    monkeypatch.setenv("ODOO_URL", "http://127.0.0.1:8069")
    monkeypatch.setenv("ODOO_DB_NAME", "odoo")
    monkeypatch.setenv("ODOO_API_KEY", "x")
    monkeypatch.setenv("ODOO_READONLY_DATABASE_URL", "postgresql://odoo_ro:x@odoo-db:5432/odoo")
    with pytest.raises(ValueError, match="own Odoo"):
        carts.main(args)


def test_consent_needs_the_container_and_a_confirmation(tmp_path: Path) -> None:
    key = tmp_path / "key"
    key.write_text("x", encoding="utf-8")
    for args in (
        ["--api-key-file", str(key), "--session", "abc", "--confirmed-synthetic"],
        ["--in-container", "--session", "abc"],
        ["--in-container", "--confirmed-synthetic"],
    ):
        with pytest.raises(ValueError, match="--consent needs"):
            carts.main([*args, "--consent", "grant"])
