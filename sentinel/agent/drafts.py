"""Human-in-the-loop approval for agent drafts.

The agent can only create 'pending' drafts. Nothing leaves the system until a person approves one,
and even then sending goes through a `Mailer`, the single place a real email integration would plug in.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional, Protocol

from ..timeutil import iso

log = logging.getLogger(__name__)


class Mailer(Protocol):
    def send(self, to: str, subject: str, body: str) -> None: ...


class LoggingMailer:
    """Default: no email integration is connected, so 'sending' is logged and nothing else."""

    def send(self, to: str, subject: str, body: str) -> None:
        log.info("SIMULATED SEND to=%s subject=%r (%d chars); no email integration is configured",
                 to, subject, len(body))


def list_drafts(conn, status: Optional[str] = None) -> list[dict]:
    sql, args = "SELECT * FROM agent_drafts", ()
    if status:
        sql, args = sql + " WHERE status = ?", (status,)
    return [dict(r) for r in conn.execute(sql + " ORDER BY id", args)]


def decide(conn, draft_id: int, approve: bool, now: datetime, mailer: Optional[Mailer] = None) -> dict:
    """Approve (and send) or reject a pending draft. Raises LookupError / ValueError on bad input."""
    row = conn.execute("SELECT * FROM agent_drafts WHERE id = ?", (draft_id,)).fetchone()
    if row is None:
        raise LookupError(f"no such draft: {draft_id}")
    if row["status"] != "pending":
        raise ValueError(f"draft {draft_id} is already {row['status']}")
    if approve:  # send first: if the mailer fails, the draft stays pending and can be retried
        (mailer or LoggingMailer()).send(row["to_contact"], row["subject"], row["body"])
    new_status = "approved" if approve else "rejected"
    conn.execute("UPDATE agent_drafts SET status = ?, decided_at = ? WHERE id = ?", (new_status, iso(now), draft_id))
    conn.commit()
    return {"draft_id": draft_id, "status": new_status, "to": row["to_contact"]}
