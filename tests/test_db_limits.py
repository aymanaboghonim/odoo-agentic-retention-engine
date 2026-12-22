"""FD-4 (#255): no database call waits forever."""

from __future__ import annotations

import ast
import os
from pathlib import Path

import psycopg
import pytest
import sqlalchemy as sa

from engine.config import (
    DB_CONNECT_TIMEOUT_SECONDS,
    DB_LOCK_TIMEOUT_MS,
    DB_STATEMENT_TIMEOUT_MS,
    db_limits,
    normalize_database_url,
)
from engine.db import create_engine
from engine.odoo import OdooReader

URL = os.environ.get("TEST_DATABASE_URL", "")
SRC = Path(__file__).resolve().parents[1] / "src" / "engine"

if not URL and os.environ.get("REQUIRE_DB_TESTS") == "1":
    raise RuntimeError("REQUIRE_DB_TESTS=1 but TEST_DATABASE_URL is not set.")

needs_db = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set.")


def _with_options(options: str) -> sa.Engine:
    url = sa.make_url(normalize_database_url(URL)).update_query_dict({"options": options})
    return create_engine(url.render_as_string(hide_password=False))


def _setting_ms(conn: sa.Connection, name: str) -> int:
    query = sa.text("SELECT setting::int FROM pg_settings WHERE name = :name")
    return int(conn.execute(query, {"name": name}).scalar_one())


def test_defaults_are_set_and_a_given_value_wins() -> None:
    limits = db_limits()
    assert limits["connect_timeout"] == DB_CONNECT_TIMEOUT_SECONDS
    assert f"lock_timeout={DB_LOCK_TIMEOUT_MS}" in limits["options"]
    given = db_limits({"connect_timeout": "1", "options": "-c lock_timeout=5"})
    assert given["connect_timeout"] == 1
    assert given["options"].endswith("-c lock_timeout=5")


@needs_db
def test_engine_connections_have_the_limits() -> None:
    engine = create_engine(normalize_database_url(URL))
    with engine.connect() as conn:
        assert _setting_ms(conn, "lock_timeout") == DB_LOCK_TIMEOUT_MS
        assert _setting_ms(conn, "statement_timeout") == DB_STATEMENT_TIMEOUT_MS
    engine.dispose()


@needs_db
def test_odoo_reader_has_the_limits() -> None:
    with OdooReader(URL)._connect() as conn:
        rows = conn.execute(
            "SELECT name, setting::int AS ms FROM pg_settings "
            "WHERE name IN ('lock_timeout', 'statement_timeout')"
        ).fetchall()
    assert {row["name"]: row["ms"] for row in rows} == {
        "lock_timeout": DB_LOCK_TIMEOUT_MS,
        "statement_timeout": DB_STATEMENT_TIMEOUT_MS,
    }


@needs_db
def test_slow_query_ends_with_an_error() -> None:
    engine = _with_options("-c statement_timeout=100")
    with engine.connect() as conn, pytest.raises(sa.exc.OperationalError) as error:
        conn.execute(sa.text("SELECT pg_sleep(5)"))
    assert isinstance(error.value.orig, psycopg.errors.QueryCanceled)
    engine.dispose()


@needs_db
def test_lock_wait_ends_with_an_error() -> None:
    engine = _with_options("-c lock_timeout=100")
    lock = sa.text("SELECT pg_advisory_xact_lock(255001)")
    with engine.begin() as holder, engine.connect() as waiter:
        holder.execute(lock)
        with pytest.raises(sa.exc.OperationalError) as error:
            waiter.execute(lock)
    assert isinstance(error.value.orig, psycopg.errors.LockNotAvailable)
    engine.dispose()


def _unlimited_connections(source: str) -> list[int]:
    """Lines that open a connection (`sa.create_engine`, `psycopg.connect`) without `db_limits`."""
    tree = ast.parse(source)
    limited_names = {
        target.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and "db_limits(" in ast.unparse(node.value)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    lines = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if ast.unparse(node.func) not in {"sa.create_engine", "psycopg.connect"}:
            continue
        values = [ast.unparse(keyword.value) for keyword in node.keywords]
        if not any("db_limits(" in value or value in limited_names for value in values):
            lines.append(node.lineno)
    return lines


def test_every_connection_uses_the_limits() -> None:
    found = {
        path.name: lines
        for path in sorted(SRC.glob("*.py"))
        if (lines := _unlimited_connections(path.read_text(encoding="utf-8")))
    }
    assert found == {}, f"open these connections with engine.config.db_limits: {found}"


def test_the_check_sees_a_connection_without_limits() -> None:
    assert _unlimited_connections("import psycopg\npsycopg.connect(url)\n") == [2]
    assert _unlimited_connections("psycopg.connect(url, **db_limits())\n") == []
