"""Acme Freight: CSV export, US Eastern local times, weights in pounds.

Quirks handled:
- Header names contain spaces and symbols ("Tracking #", "Wt (lb)").
- ETA is date-only; we treat it as end of that day (23:59 local), the most
  lenient reading, so we never flag a shipment late a day early.
- Money has "$" and thousands separators; locations are "City ST" with no comma.
"""

from __future__ import annotations

import csv
from datetime import timedelta
from typing import Iterator

from ..models import ParsedRow
from ..timeutil import parse_dt
from .base import build, clean, map_status, money, number, place

STATUS = {"DLVD": "delivered", "TRNS": "in_transit", "EXC": "exception", "HOLD": "held", "PEND": "pending"}
TZ = "America/New_York"
LB_TO_KG = 0.45359237


class AcmeFreight:
    carrier = "acme_freight"
    pattern = "acme_*.csv"

    def parse(self, path) -> Iterator[ParsedRow]:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                try:
                    yield ParsedRow(row, shipment=self._row(row))
                except (ValueError, KeyError) as exc:
                    yield ParsedRow(row, error=str(exc))

    def _row(self, row: dict):
        eta = None
        if clean(row.get("ETA")):
            try:
                eta = parse_dt(row.get("ETA"), ["%m/%d/%Y %H:%M"], TZ)
            except ValueError:  # date-only form: end of that local day
                eta = parse_dt(row.get("ETA"), ["%m/%d/%Y"], TZ) + timedelta(hours=23, minutes=59)
        lb = number(row.get("Wt (lb)"))
        return build(
            carrier=self.carrier,
            tracking_no=clean(row.get("Tracking #")).upper(),
            customer=clean(row.get("Cust")),
            origin=place(row.get("From")),
            destination=place(row.get("To")),
            status=map_status(row.get("Stat"), STATUS),
            promised_at=eta,
            last_event_at=parse_dt(row.get("LastScan"), ["%m/%d/%Y %H:%M"], TZ),
            last_event_desc=clean(row.get("Notes")),
            weight_kg=round(lb * LB_TO_KG, 3) if lb is not None else None,
            declared_value_usd=money(row.get("Value")),
        )
