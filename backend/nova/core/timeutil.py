"""Time handling.

One rule, applied everywhere: **store and compute in UTC, display in the user's
timezone.** Mixing the two is how an agent ends up telling someone to wake at
04:05 when their own clock will say 09:05 — which is worse than saying nothing.

Arithmetic (leave = departure − lead − journey) is done on aware UTC instants so
it stays correct across DST boundaries. Only formatting is localised.
"""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TZ = "UTC"


def resolve_tz(name: str | None) -> ZoneInfo:
    """Return a timezone, falling back to UTC rather than raising.

    A bad timezone string from a client must never break a plan.
    """
    if not name:
        return ZoneInfo(DEFAULT_TZ)
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return ZoneInfo(DEFAULT_TZ)


def is_valid_tz(name: str | None) -> bool:
    if not name:
        return False
    try:
        ZoneInfo(name)
        return True
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return False


def aware(dt: datetime | None) -> datetime | None:
    """Attach UTC to a naive datetime. SQLite hands them back without tzinfo."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def to_local(dt: datetime, tz: str | ZoneInfo | None) -> datetime:
    """Same instant, expressed in the user's timezone."""
    zone = tz if isinstance(tz, ZoneInfo) else resolve_tz(tz)
    return (aware(dt) or dt).astimezone(zone)


def hm(dt: datetime, tz: str | ZoneInfo | None = None) -> str:
    """A wall-clock time as the user would read it, e.g. "04:05"."""
    return to_local(dt, tz).strftime("%H:%M")


def day_label(dt: datetime, tz: str | ZoneInfo | None = None) -> str:
    return to_local(dt, tz).strftime("%d %b")


def local_now(tz: str | ZoneInfo | None = None) -> datetime:
    return datetime.now(timezone.utc).astimezone(
        tz if isinstance(tz, ZoneInfo) else resolve_tz(tz))


def at_local(dt: datetime, hour: int, minute: int, tz: str | ZoneInfo | None) -> datetime:
    """Set a wall-clock time in the user's zone, returned as a UTC instant.

    Used when a message says "15:00" — that means 15:00 where the user is, not
    15:00 UTC.
    """
    zone = tz if isinstance(tz, ZoneInfo) else resolve_tz(tz)
    local = to_local(dt, zone).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return local.astimezone(timezone.utc)
