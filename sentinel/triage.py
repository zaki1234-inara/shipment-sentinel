"""Priority scoring and the triage run that populates the work queue.

Design stance: *detection and scoring are deterministic code*. A language model is
only ever used to write the human-readable summary, only for the highest-priority
items, and always with a template fallback. The queue order never depends on a model.
"""

from __future__ import annotations

import logging
import math
import os
from datetime import datetime
from typing import Optional, Protocol

from .config import customer_tier
from .rules import Flag, detect
from .timeutil import from_iso, iso

log = logging.getLogger(__name__)


def score(row, flags: list[Flag], as_of: datetime, cfg: dict) -> float:
    base = max(cfg["base_scores"][f.code] for f in flags)
    points = base + cfg["extra_flag_points"] * (len(flags) - 1)

    promised = from_iso(row["promised_at"])
    if promised and promised < as_of:
        days_late = (as_of - promised).total_seconds() / 86400
        points += cfg["late_points_per_day"] * min(days_late, cfg["late_points_cap_days"])

    value = row["declared_value_usd"] or 0.0
    points += min(math.log10(1 + value) * cfg["value_points_scale"], cfg["value_points_cap"])

    points += cfg["tier_bonus"].get(customer_tier(cfg, row["customer"]), 0)
    return round(points, 1)


def bucket(points: float, cfg: dict) -> str:
    t = cfg["thresholds"]
    return "P1" if points >= t["P1"] else "P2" if points >= t["P2"] else "P3"


def next_action(flags: list[Flag], cfg: dict) -> str:
    top = max(flags, key=lambda f: cfg["base_scores"][f.code])
    return cfg["actions"][top.code]


class Summarizer(Protocol):
    def summarize(self, row, flags: list[Flag], action: str, priority: str, as_of: datetime) -> str: ...


class TemplateSummarizer:
    """Deterministic, zero-dependency summary. Also the fallback for the LLM path."""

    def summarize(self, row, flags, action, priority, as_of) -> str:
        what = "; ".join(f"{f.code.title()} ({f.detail})" for f in flags)
        value = row["declared_value_usd"]
        value_txt = f" Declared value ${value:,.0f}." if value else ""
        return (
            f"{row['customer']}: {row['carrier']} shipment {row['tracking_no']} "
            f"({row['origin']} to {row['destination']}). {what}.{value_txt} Next step: {action}"
        )


class LLMSummarizer:
    """Optional: rewrite P1 summaries as a short plain-English brief for the ops lead.

    The client is injected (anything with `.messages.create`), which keeps this testable
    without network access. Any failure falls back to the template summary.
    """

    def __init__(self, client, model: str, fallback: Optional[Summarizer] = None, max_tokens: int = 220):
        self.client = client
        self.model = model
        self.max_tokens = max_tokens
        self.fallback = fallback or TemplateSummarizer()

    def summarize(self, row, flags, action, priority, as_of) -> str:
        baseline = self.fallback.summarize(row, flags, action, priority, as_of)
        if priority != "P1":
            return baseline
        prompt = (
            "Rewrite this shipment exception as a two-sentence brief for a logistics operations lead. "
            "Use only the facts given; do not invent causes, dates, or amounts.\n\n" + baseline
        )
        try:
            msg = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                messages=[{"role": "user", "content": prompt}],
            )
            text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip()
            return text or baseline
        except Exception:
            log.warning("LLM summary failed for %s; using template", row["tracking_no"], exc_info=True)
            return baseline


def make_summarizer() -> Summarizer:
    """LLM summaries are opt-in: SENTINEL_LLM=1 plus ANTHROPIC_API_KEY and the `anthropic` package."""
    if os.environ.get("SENTINEL_LLM") == "1" and os.environ.get("ANTHROPIC_API_KEY"):
        try:
            import anthropic  # type: ignore

            model = os.environ.get("SENTINEL_LLM_MODEL", "claude-sonnet-5-5")
            return LLMSummarizer(anthropic.Anthropic(), model)
        except ImportError:
            log.warning("SENTINEL_LLM=1 but the 'anthropic' package is not installed; using templates")
    return TemplateSummarizer()


def run_triage(conn, as_of: datetime, cfg: dict, summarizer: Optional[Summarizer] = None) -> dict:
    """Rebuild the exception flags and work queue from current shipment data."""
    summarizer = summarizer or TemplateSummarizer()
    rows = conn.execute("SELECT * FROM shipments WHERE status != 'delivered'").fetchall()

    flag_rows, triage_rows = [], []
    for row in rows:
        flags = detect(row, as_of, cfg)
        if not flags:
            continue
        points = score(row, flags, as_of, cfg)
        priority = bucket(points, cfg)
        action = next_action(flags, cfg)
        summary = summarizer.summarize(row, flags, action, priority, as_of)
        key = (row["carrier"], row["tracking_no"])
        flag_rows += [(*key, f.code, f.detail) for f in flags]
        triage_rows.append((*key, points, priority, action, summary, iso(as_of)))

    with conn:  # single transaction: readers never see a half-built queue
        conn.execute("DELETE FROM exception_flags")
        conn.execute("DELETE FROM triage")
        conn.executemany("INSERT INTO exception_flags VALUES (?, ?, ?, ?)", flag_rows)
        conn.executemany("INSERT INTO triage VALUES (?, ?, ?, ?, ?, ?, ?)", triage_rows)

    counts = {p: sum(1 for r in triage_rows if r[3] == p) for p in ("P1", "P2", "P3")}
    return {"evaluated": len(rows), "flagged": len(triage_rows), **counts}
