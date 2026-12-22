from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# FD-4 (#255): no database call waits forever. The scan pages are bounded and normally take well
# under a second, so these are generous. A value in the database URL wins over these defaults.
DB_CONNECT_TIMEOUT_SECONDS = 10
DB_LOCK_TIMEOUT_MS = 10_000
DB_STATEMENT_TIMEOUT_MS = 30_000


class ConfigError(Exception):
    """Raised when required engine configuration is missing or invalid."""


@dataclass(frozen=True)
class EngineConfig:
    database_url: str

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> EngineConfig:
        raw = env.get("ENGINE_DATABASE_URL", "").strip()
        if not raw:
            raise ConfigError("ENGINE_DATABASE_URL must be set.")
        return cls(database_url=normalize_database_url(raw))


def normalize_database_url(url: str) -> str:
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    if url.startswith("postgresql+psycopg://"):
        return url
    raise ConfigError("ENGINE_DATABASE_URL must be a PostgreSQL URL.")


def db_limits(existing: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Connection arguments that bound the connect, lock and statement time (FD-4).

    `existing` holds the parameters already set by the caller or the URL. Its connect timeout
    is kept, and its `options` come last, so PostgreSQL applies them over these defaults.
    """
    given = existing or {}
    options = f"-c lock_timeout={DB_LOCK_TIMEOUT_MS} -c statement_timeout={DB_STATEMENT_TIMEOUT_MS}"
    if given.get("options"):
        options = f"{options} {given['options']}"
    return {
        "connect_timeout": int(given.get("connect_timeout") or DB_CONNECT_TIMEOUT_SECONDS),
        "options": options,
    }
