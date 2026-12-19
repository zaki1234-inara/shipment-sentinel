from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from .models import Shipment
from .timeutil import iso

SQL_DIR = Path(__file__).with_name("sql")


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Open the database, creating schema and views if needed (idempotent)."""
    if str(db_path) != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    for name in ("schema.sql", "views.sql"):
        conn.executescript((SQL_DIR / name).read_text(encoding="utf-8"))
    return conn


def upsert_shipment(conn: sqlite3.Connection, s: Shipment, source_file: str, now: datetime) -> str:
    """Insert or update a shipment. The most recent carrier scan wins.

    Returns 'inserted', 'updated', or 'superseded' (we already hold a same-or-newer scan).
    Feeds overlap and arrive out of order, so ordering is decided by scan time, not file order.
    """
    existing = conn.execute(
        "SELECT last_event_at FROM shipments WHERE carrier = ? AND tracking_no = ?",
        (s.carrier, s.tracking_no),
    ).fetchone()
    new_ts = iso(s.last_event_at) or ""
    if existing is not None and (existing["last_event_at"] or "") >= new_ts:
        return "superseded"
    conn.execute(
        """INSERT OR REPLACE INTO shipments
           (carrier, tracking_no, customer, origin, destination, status, promised_at,
            last_event_at, last_event_desc, weight_kg, declared_value_usd, source_file, ingested_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            s.carrier, s.tracking_no, s.customer, s.origin, s.destination, s.status,
            iso(s.promised_at), iso(s.last_event_at), s.last_event_desc,
            s.weight_kg, s.declared_value_usd, source_file, iso(now),
        ),
    )
    return "updated" if existing is not None else "inserted"
