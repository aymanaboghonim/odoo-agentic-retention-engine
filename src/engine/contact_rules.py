"""Send-time contact rules: allowed local hours and the cooldown (#227, spec contact-rules.md).

They protect the customer, so they apply to ERP runs. A synthetic run goes only to a test
destination that the operator confirmed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def cooldown_days_from_env(env: Mapping[str, str]) -> int:
    try:
        days = int(env["CAMPAIGN_COOLDOWN_DAYS"])
    except (KeyError, ValueError) as error:
        raise ValueError("CAMPAIGN_COOLDOWN_DAYS must be set to an integer") from error
    if days < 1:
        raise ValueError("CAMPAIGN_COOLDOWN_DAYS must be at least 1")
    return days


@dataclass(frozen=True)
class ContactRules:
    """`start_hour` is included and `end_hour` is not: 10 and 20 mean 10:00 to 19:59."""

    start_hour: int
    end_hour: int
    shop_timezone: ZoneInfo
    cooldown_days: int

    def __post_init__(self) -> None:
        if not 0 <= self.start_hour < self.end_hour <= 24:
            raise ValueError("contact hours must satisfy 0 <= start < end <= 24")
        if self.cooldown_days < 1:
            raise ValueError("contact cooldown must be at least 1 day")

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> ContactRules:
        """No defaults: without the hours, nothing is sent to a customer (fail closed)."""
        match = re.fullmatch(
            r"([0-9]{1,2})-([0-9]{1,2})", env.get("CONTACT_ALLOWED_HOURS", "").strip()
        )
        if match is None:
            raise ValueError("CONTACT_ALLOWED_HOURS must be set, for example 10-20")
        try:
            timezone = ZoneInfo(env.get("GATE_TIMEZONE", "").strip())
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError("GATE_TIMEZONE must be a valid IANA timezone name") from error
        return cls(int(match.group(1)), int(match.group(2)), timezone, cooldown_days_from_env(env))

    def allows(self, now: datetime, customer_timezone: str | None) -> bool:
        """Is `now` inside the hours on the customer's clock, or the shop's when none is set?

        A stored timezone that this system does not know gives False: we cannot tell the time.
        """
        if now.tzinfo is None:
            raise ValueError("contact time must be timezone-aware")
        zone = self.shop_timezone
        if customer_timezone:
            try:
                zone = ZoneInfo(customer_timezone)
            except ZoneInfoNotFoundError, ValueError:
                return False
        return self.start_hour <= now.astimezone(zone).hour < self.end_hour

    def cooldown_start(self, now: datetime) -> datetime:
        return now - timedelta(days=self.cooldown_days)
