"""Coastal Express: pipe-delimited text, ISO-8601 timestamps with UTC offsets.

Quirks handled:
- Upper-case locations ("CHARLOTTE, NC"); verbose status words instead of codes.
- Timestamps carry their own offset (Pacific time), so no timezone assumption is needed.
"""

from __future__ import annotations

import csv
from typing import Iterator

from ..models import ParsedRow
from ..timeutil import parse_iso
from .base import build, clean, map_status, money, number, place

STATUS = {
    "DELIVERED": "delivered",
    "IN TRANSIT": "in_transit",
    "EXCEPTION": "exception",
    "ON HOLD": "held",
    "LABEL CREATED": "pending",
}


class CoastalExpress:
    carrier = "coastal_express"
    pattern = "coastal_*.psv"

    def parse(self, path) -> Iterator[ParsedRow]:
        with open(path, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh, delimiter="|"):
                try:
                    yield ParsedRow(row, shipment=self._row(row))
                except (ValueError, KeyError) as exc:
                    yield ParsedRow(row, error=str(exc))

    def _row(self, row: dict):
        return build(
            carrier=self.carrier,
            tracking_no=clean(row.get("TRACKING")).upper(),
            customer=clean(row.get("ACCOUNT")),
            origin=place(row.get("ORIG")),
            destination=place(row.get("DEST")),
            status=map_status(row.get("STATUS"), STATUS),
            promised_at=parse_iso(row.get("PROMISED")),
            last_event_at=parse_iso(row.get("LAST_SCAN")),
            last_event_desc=clean(row.get("SCAN_TEXT")),
            weight_kg=number(row.get("KG")),
            declared_value_usd=money(row.get("USD")),
        )
