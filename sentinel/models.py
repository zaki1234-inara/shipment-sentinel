from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

STATUSES = ("delivered", "in_transit", "exception", "held", "pending")


@dataclass
class Shipment:
    """Canonical shipment record. Every carrier adapter maps into this."""

    carrier: str
    tracking_no: str
    customer: str
    origin: str
    destination: str
    status: str
    promised_at: Optional[datetime]
    last_event_at: Optional[datetime]
    last_event_desc: str
    weight_kg: Optional[float]
    declared_value_usd: Optional[float]


@dataclass
class ParsedRow:
    """Result of parsing one source row: either a shipment or a reason it was rejected."""

    raw: dict
    shipment: Optional[Shipment] = None
    error: Optional[str] = None
