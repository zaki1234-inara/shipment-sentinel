"""BlueLine Logistics: JSON array, nested objects, epoch timestamps, value in cents.

Quirks handled:
- Timestamps are epoch seconds in most rows but epoch milliseconds in some.
- Locations are nested objects; insured value is an integer number of cents.
"""

from __future__ import annotations

import json
from typing import Iterator

from ..models import ParsedRow
from ..timeutil import parse_epoch
from .base import build, clean, map_status, number, place

STATUS = {"DL": "delivered", "IT": "in_transit", "EX": "exception", "HD": "held", "PU": "pending"}


def _loc(obj) -> str:
    if not isinstance(obj, dict) or not obj.get("city"):
        raise ValueError("missing location")
    return place(f"{obj['city']}, {obj.get('state', '')}")


class BlueLine:
    carrier = "blueline"
    pattern = "blueline_*.json"

    def parse(self, path) -> Iterator[ParsedRow]:
        with open(path, encoding="utf-8") as fh:
            records = json.load(fh)
        if not isinstance(records, list):
            raise ValueError("expected a JSON array of shipments")
        for rec in records:
            try:
                yield ParsedRow(rec, shipment=self._row(rec))
            except (ValueError, KeyError, TypeError) as exc:
                yield ParsedRow(rec if isinstance(rec, dict) else {"value": rec}, error=str(exc))

    def _row(self, rec: dict):
        event = rec.get("lastEvent") or {}
        cents = number(rec.get("insuredValueCents"))
        return build(
            carrier=self.carrier,
            tracking_no=clean(rec.get("trackingNumber")).upper(),
            customer=clean(rec.get("customerRef")),
            origin=_loc(rec.get("origin")),
            destination=_loc(rec.get("destination")),
            status=map_status(rec.get("statusCode"), STATUS),
            promised_at=parse_epoch(rec.get("promisedDeliveryEpoch")),
            last_event_at=parse_epoch(event.get("ts")),
            last_event_desc=clean(event.get("text")),
            weight_kg=number(rec.get("weightKg")),
            declared_value_usd=round(cents / 100.0, 2) if cents is not None else None,
        )
