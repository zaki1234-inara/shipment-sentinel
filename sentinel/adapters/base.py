"""Shared helpers and validation for carrier adapters."""

from __future__ import annotations

import re
from typing import Iterator, Optional, Protocol

from ..models import STATUSES, ParsedRow, Shipment


class Adapter(Protocol):
    carrier: str
    pattern: str  # glob used to discover this carrier's files in the data dir

    def parse(self, path) -> Iterator[ParsedRow]: ...


def clean(value) -> str:
    """Collapse whitespace; None-safe."""
    return re.sub(r"\s+", " ", str(value if value is not None else "")).strip()


def money(value) -> Optional[float]:
    s = clean(value).replace("$", "").replace(",", "")
    if not s:
        return None
    return float(s)


def number(value) -> Optional[float]:
    s = clean(value)
    return float(s) if s else None


_PLACE = re.compile(r"^(?P<city>.+?)[,\s]+(?P<state>[A-Za-z]{2})$")


def place(value) -> str:
    """Normalize 'charlotte nc', 'CHARLOTTE, NC' -> 'Charlotte, NC'."""
    m = _PLACE.match(clean(value))
    if not m:
        raise ValueError(f"unparseable location: {value!r}")
    return f"{m['city'].title()}, {m['state'].upper()}"


def map_status(raw, table: dict) -> str:
    key = clean(raw).upper()
    if key not in table:
        raise ValueError(f"unknown status code: {raw!r}")
    return table[key]


def build(**kw) -> Shipment:
    """Validate and construct a canonical Shipment. Raises ValueError on bad data."""
    if not kw["tracking_no"]:
        raise ValueError("missing tracking number")
    if kw["status"] not in STATUSES:
        raise ValueError(f"invalid status: {kw['status']!r}")
    for f in ("weight_kg", "declared_value_usd"):
        if kw[f] is not None and kw[f] < 0:
            raise ValueError(f"negative {f}")
    kw["customer"] = kw["customer"] or "UNKNOWN"
    return Shipment(**kw)
