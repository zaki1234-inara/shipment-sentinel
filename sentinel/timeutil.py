"""Timezone-safe parsing helpers. Everything is normalized to UTC internally."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

ISO_FMT = "%Y-%m-%dT%H:%M:%SZ"


def to_utc(dt: datetime, tz: Optional[str] = None) -> datetime:
    """Attach `tz` to a naive datetime (carrier local time) and convert to UTC."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(tz or "UTC"))
    return dt.astimezone(timezone.utc)


def parse_dt(raw: Optional[str], formats: Iterable[str], tz: Optional[str] = None) -> Optional[datetime]:
    raw = (raw or "").strip()
    if not raw:
        return None
    for fmt in formats:
        try:
            return to_utc(datetime.strptime(raw, fmt), tz)
        except ValueError:
            continue
    raise ValueError(f"unparseable datetime: {raw!r}")


def parse_iso(raw: Optional[str]) -> Optional[datetime]:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return to_utc(datetime.fromisoformat(raw.replace("Z", "+00:00")))
    except ValueError:
        raise ValueError(f"unparseable datetime: {raw!r}") from None


def parse_epoch(value) -> Optional[datetime]:
    """Epoch seconds, or milliseconds (one carrier mixes both in the same feed)."""
    if value in (None, ""):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"unparseable epoch: {value!r}") from None
    if v > 1e11:
        v /= 1000.0
    return datetime.fromtimestamp(v, tz=timezone.utc)


def iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.astimezone(timezone.utc).strftime(ISO_FMT) if dt else None


def from_iso(s: Optional[str]) -> Optional[datetime]:
    return datetime.strptime(s, ISO_FMT).replace(tzinfo=timezone.utc) if s else None
