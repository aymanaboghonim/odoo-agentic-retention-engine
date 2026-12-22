from __future__ import annotations

import json
import re
import threading
from datetime import UTC, date, datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest

from engine import odoo
from engine.coupon_code import coupon_code_for_run
from engine.odoo import (
    AbandonedCart,
    CartLine,
    JsonTwoClient,
    OdooApiError,
    OdooConfigError,
    OdooSettings,
    OrderAmounts,
    cart_to_proposal_inputs,
    coupon_maximum,
)

ENV = {
    "ODOO_URL": "http://127.0.0.1:8070",
    "ODOO_DB_NAME": "odoo",
    "ODOO_API_KEY": "test-key-not-real",
    "ODOO_READONLY_DATABASE_URL": "postgresql://ro@127.0.0.1/odoo",
}


def test_settings_require_all_values() -> None:
    with pytest.raises(OdooConfigError, match="ODOO_API_KEY"):
        OdooSettings.from_env({k: v for k, v in ENV.items() if k != "ODOO_API_KEY"})


@pytest.mark.parametrize("url", ["https://odoo.example.com", "http://10.0.0.5:8069"])
def test_settings_reject_non_local_hosts(url: str) -> None:
    with pytest.raises(OdooConfigError, match="loopback"):
        OdooSettings.from_env({**ENV, "ODOO_URL": url})


def test_settings_allow_listed_host_and_default_expiry() -> None:
    settings = OdooSettings.from_env(
        {**ENV, "ODOO_URL": "http://odoo:8069/", "ODOO_ALLOWED_HOSTS": "odoo"}
    )
    assert settings.url == "http://odoo:8069"
    assert settings.coupon_days == 7


def _line(price: str, qty: str, cost: str | None) -> CartLine:
    return CartLine(
        1,
        "Lamp",
        "L1",
        "decor",
        Decimal(qty),
        Decimal(price),
        Decimal(cost) if cost is not None else None,
    )


def _cart(*lines: CartLine) -> AbandonedCart:
    return AbandonedCart(
        1,
        "S1",
        9,
        "Test",
        "t@example.com",
        "ar_001",
        "USD",
        Decimal(0),
        datetime(2026, 11, 1, tzinfo=UTC),
        lines,
    )


def test_gate_inputs_sum_price_and_cost() -> None:
    total, cost = cart_to_proposal_inputs(_cart(_line("80", "2", "50"), _line("12", "1", "5")))
    assert (total, cost) == (Decimal("172"), Decimal("105"))


def test_gate_inputs_cost_unknown_when_any_line_has_no_cost() -> None:
    total, cost = cart_to_proposal_inputs(_cart(_line("80", "1", "50"), _line("12", "1", None)))
    assert total == Decimal("92")
    assert cost is None


def test_age_hours() -> None:
    cart = _cart(_line("1", "1", "1"))
    assert cart.age_hours(datetime(2026, 11, 1, 11, tzinfo=UTC)) == 11


def test_execution_lookup_uses_current_abandoned_delay() -> None:
    reader = odoo.OdooReader(ENV["ODOO_READONLY_DATABASE_URL"])
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.execute.return_value.fetchone.return_value = None
    now = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
    with patch.object(reader, "_connect", return_value=connection):
        assert reader.get_abandoned_cart(42, now=now) is None
    query, parameters = connection.execute.call_args.args
    assert "so.id = %(order_id)s" in query
    assert "so.date_order <= %(now)s - w.cart_abandoned_delay" in query
    assert parameters == {"order_id": 42, "now": now.replace(tzinfo=None)}


class _Recorder(BaseHTTPRequestHandler):
    calls: list[dict[str, Any]] = []
    replies: dict[str, object] = {}
    reply_queues: dict[str, list[object]] = {}

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).calls.append(
            {"path": self.path, "body": body, "auth": self.headers["Authorization"]}
        )
        queue = type(self).reply_queues.get(self.path, [])
        reply = queue.pop(0) if queue else type(self).replies.get(self.path, 404)
        status = reply if isinstance(reply, int) else 200
        self.send_response(status)
        self.end_headers()
        if not isinstance(reply, int):
            self.wfile.write(json.dumps(reply).encode())

    def log_message(self, *args: object) -> None:
        return


@pytest.fixture
def server() -> Any:
    _Recorder.calls = []
    _Recorder.replies = {}
    _Recorder.reply_queues = {}
    httpd = HTTPServer(("127.0.0.1", 0), _Recorder)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()
    thread.join()


def _client(server: HTTPServer) -> JsonTwoClient:
    url = f"http://127.0.0.1:{server.server_address[1]}"
    return JsonTwoClient(OdooSettings.from_env({**ENV, "ODOO_URL": url}))


def test_activity_uses_json2_with_bearer_key(server: HTTPServer) -> None:
    _Recorder.replies = {
        "/json/2/ir.model/search": [77],
        "/json/2/mail.activity/create": [501],
    }
    activity = _client(server).create_activity(
        order_id=12, summary="Retention offer", note="note", deadline=date(2026, 11, 8)
    )
    assert activity == 501
    created = _Recorder.calls[-1]
    assert created["auth"] == "bearer test-key-not-real"
    assert created["body"]["vals_list"][0]["res_model_id"] == 77
    assert created["body"]["vals_list"][0]["res_id"] == 12


TERMS: dict[str, Any] = {
    "code": "RET-ABC",
    "percent": Decimal("10"),
    "max_amount": Decimal("5.75"),
    "currency_id": 1,
    "partner_id": 9,
    "expires": date(2026, 11, 12),
}


def test_coupon_is_created_as_program_and_card(server: HTTPServer) -> None:
    card = {
        "id": 32,
        "code": "RET-ABC",
        "partner_id": [9, "Synthetic"],
        "program_id": [31, "Retention offer RET-ABC"],
        "points": 1,
        "expiration_date": "2026-11-12",
        "active": True,
    }
    program = {
        "id": 31,
        "program_type": "coupons",
        "trigger": "with_code",
        "date_to": "2026-11-12",
        "active": True,
        "reward_ids": [41],
        "currency_id": [1, "USD"],
    }
    reward = {
        "reward_type": "discount",
        "discount_mode": "percent",
        "discount": 10.0,
        "discount_max_amount": 5.75,
        "discount_applicability": "order",
        "required_points": 1.0,
    }
    _Recorder.reply_queues = {
        "/json/2/loyalty.card/search_read": [[], [card]],
        "/json/2/loyalty.program/search_read": [[], [program]],
        "/json/2/loyalty.program/create": [[31]],
        "/json/2/loyalty.card/create": [[32]],
        "/json/2/loyalty.reward/search_read": [[reward], [reward]],
    }
    coupon = _client(server).create_coupon(**TERMS)
    assert (coupon.program_id, coupon.card_id, coupon.code) == (31, 32, "RET-ABC")
    program = next(c for c in _Recorder.calls if c["path"].endswith("loyalty.program/create"))
    program_body = cast(dict[str, Any], program["body"])
    reward = program_body["vals_list"][0]["reward_ids"][0][2]
    assert reward["discount"] == 10.0
    assert reward["discount_mode"] == "percent"
    assert reward["discount_max_amount"] == 5.75
    assert program_body["vals_list"][0]["currency_id"] == 1
    card = next(c for c in _Recorder.calls if c["path"].endswith("loyalty.card/create"))
    card_body = cast(dict[str, Any], card["body"])
    assert card_body["vals_list"][0]["partner_id"] == 9


def test_coupon_creation_is_idempotent_by_code(server: HTTPServer) -> None:
    card = {
        "id": 5,
        "code": "RET-ABC",
        "partner_id": [9, "Synthetic"],
        "program_id": [31, "Retention offer RET-ABC"],
        "points": 1,
        "expiration_date": "2026-11-12",
        "active": True,
    }
    program = {
        "id": 31,
        "program_type": "coupons",
        "trigger": "with_code",
        "date_to": "2026-11-12",
        "active": True,
        "reward_ids": [41],
        "currency_id": [1, "USD"],
    }
    reward = {
        "reward_type": "discount",
        "discount_mode": "percent",
        "discount": 10,
        "discount_max_amount": 5.75,
        "discount_applicability": "order",
        "required_points": 1,
    }
    _Recorder.reply_queues = {
        "/json/2/loyalty.card/search_read": [[card]],
        "/json/2/loyalty.program/search_read": [[program]],
        "/json/2/loyalty.reward/search_read": [[reward]],
    }
    coupon = _client(server).create_coupon(**TERMS)
    assert (coupon.program_id, coupon.card_id) == (31, 5)
    assert not any(c["path"].endswith("/create") for c in _Recorder.calls)


def test_existing_coupon_with_mismatched_terms_is_refused(server: HTTPServer) -> None:
    _Recorder.replies = {
        "/json/2/loyalty.card/search_read": [
            {
                "id": 5,
                "code": "RET-ABC",
                "partner_id": [10, "Other synthetic user"],
                "program_id": [31, "Retention offer RET-ABC"],
                "points": 1,
                "expiration_date": "2026-11-12",
                "active": True,
            }
        ]
    }
    with pytest.raises(OdooApiError, match="approved terms"):
        _client(server).create_coupon(**TERMS)
    assert len(_Recorder.calls) == 1


def test_partial_coupon_program_is_reused_only_when_terms_match(server: HTTPServer) -> None:
    program = {
        "id": 31,
        "program_type": "coupons",
        "trigger": "with_code",
        "date_to": "2026-11-12",
        "active": True,
        "reward_ids": [41],
        "currency_id": [1, "USD"],
    }
    card = {
        "id": 32,
        "code": "RET-ABC",
        "partner_id": [9, "Synthetic"],
        "program_id": [31, "Retention offer RET-ABC"],
        "points": 1,
        "expiration_date": "2026-11-12",
        "active": True,
    }
    reward = {
        "reward_type": "discount",
        "discount_mode": "percent",
        "discount": 10,
        "discount_max_amount": 5.75,
        "discount_applicability": "order",
        "required_points": 1,
    }
    _Recorder.reply_queues = {
        "/json/2/loyalty.card/search_read": [[], [card]],
        "/json/2/loyalty.program/search_read": [[program], [program]],
        "/json/2/loyalty.card/create": [[32]],
        "/json/2/loyalty.reward/search_read": [[reward], [reward]],
    }
    coupon = _client(server).create_coupon(**TERMS)
    assert (coupon.program_id, coupon.card_id) == (31, 32)
    assert not any(c["path"].endswith("loyalty.program/create") for c in _Recorder.calls)


@pytest.mark.parametrize(
    ("reward_change", "program_change"),
    [
        ({"discount_max_amount": 0.0}, {}),  # Odoo reads 0 as "no maximum"
        ({"discount_max_amount": 5.76}, {}),
        ({"discount_max_amount": None}, {}),
        ({}, {"currency_id": [2, "EUR"]}),
    ],
)
def test_coupon_with_another_maximum_is_refused(
    server: HTTPServer, reward_change: dict[str, Any], program_change: dict[str, Any]
) -> None:
    """OA-8: a reused program must hold the approved maximum, in the currency of the cart."""
    program = {
        "id": 31,
        "program_type": "coupons",
        "trigger": "with_code",
        "date_to": "2026-11-12",
        "active": True,
        "reward_ids": [41],
        "currency_id": [1, "USD"],
        **program_change,
    }
    reward = {
        "reward_type": "discount",
        "discount_mode": "percent",
        "discount": 10,
        "discount_max_amount": 5.75,
        "discount_applicability": "order",
        "required_points": 1,
        **reward_change,
    }
    _Recorder.replies = {
        "/json/2/loyalty.card/search_read": [],
        "/json/2/loyalty.program/search_read": [program],
        "/json/2/loyalty.reward/search_read": [reward],
    }
    with pytest.raises(OdooApiError):
        _client(server).create_coupon(**TERMS)
    assert not any(c["path"].endswith("/create") for c in _Recorder.calls)


@pytest.mark.parametrize("percent", ["0", "-5", "100", "NaN"])
def test_coupon_percent_must_be_a_real_discount(server: HTTPServer, percent: str) -> None:
    with pytest.raises(OdooApiError, match="terms are invalid"):
        _client(server).create_coupon(**{**TERMS, "percent": Decimal(percent)})
    assert _Recorder.calls == []


def test_coupon_client_has_no_second_percent_limit(server: HTTPServer) -> None:
    """ADR-0040: a percent above 15 that the gate approved reaches Odoo."""
    _Recorder.replies = {"/json/2/loyalty.card/search_read": 500}
    with pytest.raises(OdooApiError):
        _client(server).create_coupon(**{**TERMS, "percent": Decimal(18)})
    assert len(_Recorder.calls) == 1


@pytest.mark.parametrize("maximum", ["0", "-1", "0.001", "5.755", "NaN", "Infinity"])
def test_coupon_without_a_real_maximum_is_never_created(server: HTTPServer, maximum: str) -> None:
    with pytest.raises(OdooApiError, match="maximum"):
        _client(server).create_coupon(**{**TERMS, "max_amount": Decimal(maximum)})
    assert _Recorder.calls == []


@pytest.mark.parametrize(
    ("approved", "eligible", "untaxed", "total", "maximum"),
    [
        ("5", "100", "100", "100", "5.00"),  # no tax
        ("5", "100", "100", "115", "5.75"),  # prices without tax
        ("5.75", "115", "100", "115", "5.75"),  # prices with tax
        ("5", "100", "10100", "11615", "5.75"),  # the order grew after the approval
        ("5", "100", "10100", "10100", "5.00"),
    ],
)
def test_coupon_maximum_is_the_approved_amount_with_tax(
    approved: str, eligible: str, untaxed: str, total: str, maximum: str
) -> None:
    order = OrderAmounts(1, "USD", Decimal(untaxed), Decimal(total))
    assert coupon_maximum(Decimal(approved), Decimal(eligible), order) == Decimal(maximum)


@pytest.mark.parametrize(
    ("approved", "untaxed", "total"),
    [("0", "100", "100"), ("5", "0", "0"), ("5", "100", "90"), ("5", "NaN", "100")],
)
def test_coupon_maximum_refuses_strange_amounts(approved: str, untaxed: str, total: str) -> None:
    order = OrderAmounts(1, "USD", Decimal(untaxed), Decimal(total))
    with pytest.raises(OdooApiError, match="cannot be computed"):
        coupon_maximum(Decimal(approved), Decimal(100), order)


@pytest.mark.parametrize(
    "change",
    [{"state": "sale"}, {"partner_id": [10, "Other"]}, {"price_total": None}],
)
def test_order_amounts_need_the_open_cart_of_the_customer(
    server: HTTPServer, change: dict[str, Any]
) -> None:
    row = {
        "id": 7,
        "partner_id": [9, "Synthetic"],
        "state": "draft",
        "currency_id": [1, "USD"],
    }
    lines = [
        {"price_subtotal": 60.0, "price_total": 69.0},
        {"price_subtotal": 40.0, "price_total": 46.0},
    ]
    orders, goods = "/json/2/sale.order/search_read", "/json/2/sale.order.line/search_read"
    _Recorder.replies = {orders: [row], goods: lines}
    assert _client(server).order_amounts(7, partner_id=9) == OrderAmounts(
        1, "USD", Decimal(100), Decimal(115)
    )
    # A delivery line would add tax that the discount does not cover.
    body = cast(dict[str, Any], _Recorder.calls[-1]["body"])
    assert ["is_delivery", "=", False] in body["domain"]
    price = change.pop("price_total", 46.0)
    _Recorder.replies = {
        orders: [{**row, **change}],
        goods: [lines[0], {**lines[1], "price_total": price}],
    }
    with pytest.raises(OdooApiError):
        _client(server).order_amounts(7, partner_id=9)


def test_coupon_code_uses_stable_run_identity() -> None:
    assert coupon_code_for_run("run-1") == coupon_code_for_run("run-1")
    assert coupon_code_for_run("run-1") != coupon_code_for_run("run-2")
    assert re.fullmatch(r"RET-[0-9A-F]{32}", coupon_code_for_run("run-1"))
    with pytest.raises(ValueError):
        coupon_code_for_run("")


def test_http_error_does_not_leak_key(server: HTTPServer) -> None:
    with pytest.raises(OdooApiError) as caught:
        _client(server).call("res.partner", "search", {})
    assert "test-key-not-real" not in str(caught.value)


def test_no_sql_write_path_in_adapter() -> None:
    source = Path(odoo.__file__).read_text(encoding="utf-8")
    assert not re.search(
        r"\b(INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|TRUNCATE\s+(?:TABLE\s+)?\w+)\b",
        source,
        re.I,
    )
    reader_methods = {name for name in dir(odoo.OdooReader) if not name.startswith("__")}
    assert reader_methods == {
        "scan_abandoned_carts",
        "scan_synthetic_review_carts",
        "verify_synthetic_readonly_role",
        # #85 (Q12): read-only ERP scan, role check, and F-042 module preflight.
        "scan_erp_carts",
        "verify_readonly_role",
        "verify_loyalty_module_installed",
        "get_synthetic_review_cart",
        "get_cart",
        "get_abandoned_cart",
        "_connect",
        "_cart",
    }
