"""Exception detection. Deterministic and explainable: every flag says why it fired."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from .timeutil import from_iso

# Free-text scan descriptions are where carriers hide the bad news.
TEXT_RULES = {
    "LOST": re.compile(r"\b(unable to locate|cannot locate|can't locate|lost|missing)\b", re.I),
    "DAMAGE": re.compile(r"\b(damaged?|crushed|torn|leaking|wet)\b", re.I),
    "CUSTOMS": re.compile(r"\b(customs|clearance)\b", re.I),
    "ADDRESS": re.compile(r"\b(incorrect address|bad address|undeliverable|no such address|address issue)\b", re.I),
}


@dataclass(frozen=True)
class Flag:
    code: str
    detail: str


def detect(row, as_of: datetime, cfg: dict) -> list[Flag]:
    """Return the exception flags for one shipment row (dict-like with canonical columns)."""
    if row["status"] == "delivered":
        return []

    flags: list[Flag] = []
    desc = row["last_event_desc"] or ""

    for code, pattern in TEXT_RULES.items():
        if pattern.search(desc):
            flags.append(Flag(code, f'last scan reads "{desc}"'))

    if row["status"] == "held" and not any(f.code == "CUSTOMS" for f in flags):
        flags.append(Flag("HELD", "Carrier reports the shipment is on hold"))

    promised = from_iso(row["promised_at"])
    if promised and promised < as_of:
        days = (as_of - promised).total_seconds() / 86400
        flags.append(Flag("LATE", f"{days:.1f} days past the promised delivery date"))

    last = from_iso(row["last_event_at"])
    if row["status"] == "in_transit" and last:
        idle = (as_of - last).total_seconds() / 3600
        if idle > cfg["stalled_hours"]:
            flags.append(Flag("STALLED", f"No carrier scan for {idle:.0f} hours"))

    return flags
