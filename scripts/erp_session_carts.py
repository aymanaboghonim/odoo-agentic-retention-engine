"""Two new synthetic customers with one abandoned cart each, for a live AWS session (#182).

A cart whose message went out gets no other run, so a later session needs new carts. Run it from
the owner's machine through a Session Manager port forward to the isolated MVP Odoo (runbook
`docs/runbooks/aws-mvp.md`), or with `--in-container` in the operator container (#251). Writes go
through the supported JSON-2 API only (never SQL), and records are found by a fixed reference
first, so a re-run creates nothing twice. `--session NAME` gives a session its own two customers.

Preflight (default) writes nothing. It requires a loopback URL and the `eligible` fixture
customer of `scripts.erp_minimal_fixtures`, so it refuses an Odoo that is not ours. Creating
needs `--confirmed-synthetic`. Not checked: engine consent, cart eligibility in the engine.

    python -m scripts.erp_session_carts --api-key-file ~/.config/aorte/odoo-api-key
    python -m scripts.erp_session_carts --in-container --session NAME --confirmed-synthetic \
        --consent grant
"""

from __future__ import annotations

import argparse
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from scripts.erp_minimal_fixtures import (
    FIXTURE_DOMAIN,
    FIXTURE_PREFIX,
    Client,
    _find,
    _one_id,
    _stage,
)
from scripts.gated_execution_review import _as_records, _review_product, _review_website

KEYS = ("ladder-1", "ladder-2")
DATABASE = "odoo"
CART_AGE = timedelta(days=7)


def run(
    client: Client,
    *,
    confirmed_synthetic: bool,
    keys: Sequence[str] = KEYS,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, tuple[int, int]]:
    started = time.monotonic()
    _stage("preflight", started, status="started")
    marker = _as_records(
        client.call(
            "res.partner",
            "search_read",
            {
                "domain": [["ref", "=", f"{FIXTURE_PREFIX}-eligible"]],
                "fields": ["email"],
                "limit": 2,
            },
        ),
        "fixture marker lookup",
    )
    if [m.get("email") for m in marker] != [f"{FIXTURE_PREFIX}-eligible@{FIXTURE_DOMAIN}"]:
        raise ValueError("this Odoo does not hold the synthetic fixtures; refusing to write")
    product, price, cost, category = _review_product(
        client.call(
            "product.product",
            "search_read",
            {
                "domain": [
                    ["name", "=", "Customizable Desk"],
                    ["sale_ok", "=", True],
                    ["list_price", ">", 0],
                    ["standard_price", ">", 0],
                ],
                "fields": ["id", "list_price", "standard_price", "categ_id"],
                "limit": 1,
            },
        )
    )
    website_id, _ = _review_website(
        client.call(
            "website",
            "search_read",
            {"domain": [], "fields": ["id", "name"], "order": "id asc", "limit": 1},
        )
    )
    _stage(
        "preflight",
        started,
        status="passed",
        price=price,
        cost=cost,
        category=repr(category),
        writes=0,
    )
    existing = [
        key
        for key in keys
        if _find(client, "res.partner", [["ref", "=", f"{FIXTURE_PREFIX}-{key}"]]) is not None
    ]
    _stage("preflight", started, customers_already_present=len(existing), to_create=len(keys))
    if not confirmed_synthetic:
        return {}
    stamp = (now() - CART_AGE).strftime("%Y-%m-%d %H:%M:%S")
    created: dict[str, tuple[int, int]] = {}
    for index, key in enumerate(keys, start=1):
        ref = f"{FIXTURE_PREFIX}-{key}"
        partner = _find(client, "res.partner", [["ref", "=", ref]])
        if partner is None:
            values: dict[str, object] = {
                "name": f"Q12 fixture {key}",
                "ref": ref,
                "email": f"{ref}@{FIXTURE_DOMAIN}",
                "lang": "en_US",
            }
            partner = _one_id(
                client.call("res.partner", "create", {"vals_list": [values]}), f"customer {key}"
            )
        order_ref = f"{ref}-1"
        order = _find(client, "sale.order", [["client_order_ref", "=", order_ref]])
        if order is None:
            # A named session's carts hold 1 and 2 units, so their totals reach different offers.
            units = 1 if keys is KEYS else index
            line = {"product_id": product, "product_uom_qty": units, "price_unit": float(price)}
            order = _one_id(
                client.call(
                    "sale.order",
                    "create",
                    {
                        "vals_list": [
                            {
                                "partner_id": partner,
                                "website_id": website_id,
                                "date_order": stamp,
                                "client_order_ref": order_ref,
                                "order_line": [[0, 0, line]],
                            }
                        ]
                    },
                ),
                f"cart {key}",
            )
        created[key] = (partner, order)
        _stage("create", started, key=key, progress=f"{index}/{len(keys)}")
    for key, (partner, order) in created.items():
        print(f"created {key}: customer_id={partner} order_id={order}", flush=True)
    return created


def session_keys(session: str | None) -> tuple[str, ...]:
    """Letters only: a long number in a name or address could look like a phone number."""
    if session is None:
        return KEYS
    if not re.fullmatch(r"[a-z]{1,30}", session):
        raise ValueError("--session must be 1 to 30 lowercase letters")
    return tuple(f"{session}-{index}" for index in ("one", "two"))


def record_consent(
    customers: Sequence[int], action: str, session: str, env: Mapping[str, str]
) -> None:
    from engine.config import EngineConfig
    from engine.db import create_engine
    from engine.privacy import PrivacyRepository, PrivacySettings

    engine = create_engine(EngineConfig.from_env(env).database_url)
    try:
        repo = PrivacyRepository(engine, PrivacySettings.from_env(env))
        for customer in customers:
            repo.set_consent(
                str(customer),
                "email",
                "opted_in" if action == "grant" else "opted_out",
                source=f"synthetic-session-{session}",
            )
    finally:
        engine.dispose()
    print(f"stage=consent action={action} customers={len(customers)}", flush=True)


def main(argv: Sequence[str] | None = None) -> int:
    from engine.odoo import JsonTwoClient, OdooSettings

    parser = argparse.ArgumentParser(description="Synthetic carts for a live AWS session")
    parser.add_argument("--url", default="http://127.0.0.1:18069", help="SSM port forward")
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--api-key-file", type=Path)
    where.add_argument(
        "--in-container", action="store_true", help="use the operator container's own settings"
    )
    parser.add_argument("--session", help="lowercase letters; new customers for this session")
    parser.add_argument("--consent", choices=["grant", "revoke"], help="with --in-container only")
    parser.add_argument("--confirmed-synthetic", action="store_true")
    args = parser.parse_args(argv)
    keys = session_keys(args.session)
    if args.consent and not (args.in_container and args.session and args.confirmed_synthetic):
        raise ValueError("--consent needs --in-container, --session and --confirmed-synthetic")
    if args.in_container:
        if os.environ.get("FULL_STACK_SYNTHETIC_ISOLATED") != "YES":
            raise ValueError("FULL_STACK_SYNTHETIC_ISOLATED=YES is required")
        settings = OdooSettings.from_env(os.environ)
        if settings.url != "http://odoo:8069" or settings.database != DATABASE:
            raise ValueError("--in-container works only with the isolated stack's own Odoo")
    else:
        parts = urlsplit(args.url)
        if parts.scheme != "http" or parts.hostname not in {"127.0.0.1", "localhost"}:
            raise ValueError("--url must be a loopback port forward")
        settings = OdooSettings(
            url=args.url.rstrip("/"),
            database=DATABASE,
            api_key=args.api_key_file.read_text(encoding="utf-8").strip(),
            readonly_database_url="",
        )
    client = JsonTwoClient(settings)
    if args.consent == "revoke":  # never creates anything
        found = [
            _find(client, "res.partner", [["ref", "=", f"{FIXTURE_PREFIX}-{key}"]]) for key in keys
        ]
        customers = [partner for partner in found if partner is not None]
    else:
        created = run(client, confirmed_synthetic=args.confirmed_synthetic, keys=keys)
        customers = [partner for partner, _order in created.values()]
    if args.consent:
        record_consent(customers, args.consent, args.session, os.environ)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
