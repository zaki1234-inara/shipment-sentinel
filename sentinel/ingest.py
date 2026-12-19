from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from .adapters import ADAPTERS
from .adapters.base import Adapter
from .storage import upsert_shipment
from .timeutil import iso

log = logging.getLogger(__name__)


def ingest_file(conn, adapter: Adapter, path: Path, now: datetime) -> dict:
    stats = {"file": path.name, "carrier": adapter.carrier, "read": 0, "loaded": 0, "inserted": 0,
             "updated": 0, "superseded": 0, "rejected": 0}
    # Re-ingesting a file replaces its quarantine entries instead of duplicating them.
    conn.execute("DELETE FROM rejects WHERE source_file = ?", (path.name,))

    def reject(reason: str, raw: dict) -> None:
        stats["rejected"] += 1
        conn.execute(
            "INSERT INTO rejects (carrier, source_file, reason, raw_json, ingested_at) VALUES (?, ?, ?, ?, ?)",
            (adapter.carrier, path.name, reason, json.dumps(raw, default=str), iso(now)),
        )

    try:
        for parsed in adapter.parse(path):
            stats["read"] += 1
            if parsed.error:
                reject(parsed.error, parsed.raw)
                continue
            outcome = upsert_shipment(conn, parsed.shipment, path.name, now)
            stats[outcome] += 1  # inserted | updated | superseded
            if outcome != "superseded":
                stats["loaded"] += 1
    except Exception as exc:  # one corrupt file must not stop the other carriers
        log.exception("failed reading %s", path)
        reject(f"unreadable file: {exc}", {"file": path.name})

    conn.execute(
        """INSERT INTO ingest_runs
           (started_at, carrier, source_file, rows_read, rows_loaded, rows_superseded, rows_rejected)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (iso(now), adapter.carrier, path.name, stats["read"], stats["loaded"], stats["superseded"], stats["rejected"]),
    )
    conn.commit()
    return stats


def ingest_dir(conn, data_dir: str | Path, now: datetime | None = None) -> dict:
    """Load every recognized carrier file in `data_dir`. Safe to run repeatedly."""
    now = now or datetime.now(timezone.utc)
    files = []
    for adapter in ADAPTERS:
        for path in sorted(Path(data_dir).glob(adapter.pattern)):
            files.append(ingest_file(conn, adapter, path, now))
    keys = ("read", "loaded", "inserted", "updated", "superseded", "rejected")
    totals = {k: sum(f[k] for f in files) for k in keys}
    return {"files": files, "totals": totals}
