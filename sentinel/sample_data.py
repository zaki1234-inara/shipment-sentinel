"""Generate realistic, deliberately messy carrier feeds (deterministic for a given seed).

Three fictional carriers, three formats, and the kinds of mess real integrations hit:
duplicates, out-of-order rows, mixed units and timezones, junk rows, stray whitespace.
"""

from __future__ import annotations

import csv
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

CUSTOMERS = [
    "Northgate Medical Supply", "Orchard Pharmacy Group", "Brightside Grocers", "Alder Robotics",
    "Tidewater Electronics", "Hartley & Sons Hardware", "Lumen Apparel", "Redwood Furniture Co",
]
CITIES = [
    ("Charlotte", "NC"), ("Richmond", "VA"), ("Atlanta", "GA"), ("Columbus", "OH"), ("Dallas", "TX"),
    ("Denver", "CO"), ("Seattle", "WA"), ("Phoenix", "AZ"), ("Chicago", "IL"), ("Newark", "NJ"),
    ("Nashville", "TN"), ("Sacramento", "CA"),
]
SCENARIOS = [
    ("delivered", 55), ("in_transit", 22), ("late", 7), ("stalled", 5), ("damage", 2.5),
    ("lost", 1), ("customs", 2), ("address", 2.5), ("held", 1.5),
]
FLAWS = ("no_tracking", "bad_date", "neg_weight", "bad_status")
LB = 0.45359237


def _h(x: float) -> timedelta:
    return timedelta(hours=x)


def _scenario(rng: random.Random, as_of: datetime, name: str):
    """-> (status, promised, last_event, description)"""
    if name == "delivered":
        promised = as_of - _h(rng.uniform(24, 240))
        return "delivered", promised, promised + _h(rng.uniform(-30, 14)), rng.choice(
            ["Delivered - signed by front desk", "Delivered to dock", "Delivered - left with receiver"])
    if name == "in_transit":
        return "in_transit", as_of + _h(rng.uniform(26, 120)), as_of - _h(rng.uniform(1, 30)), rng.choice(
            ["Departed origin facility", "Arrived at regional hub", "In transit to destination", "Out for delivery"])
    if name == "late":
        return "in_transit", as_of - _h(rng.uniform(30, 150)), as_of - _h(rng.uniform(2, 24)), \
            "In transit - delayed, new ETA pending"
    if name == "stalled":
        return "in_transit", as_of + _h(rng.uniform(-10, 72)), as_of - _h(rng.uniform(52, 130)), \
            "Arrived at regional hub"
    promised, last = as_of + _h(rng.uniform(-24, 48)), as_of - _h(rng.uniform(2, 40))
    if name == "damage":
        return "exception", promised, last, "Package damaged - crushed corner reported at hub"
    if name == "lost":
        return "exception", promised, as_of - _h(rng.uniform(60, 140)), "Unable to locate package at sort facility"
    if name == "customs":
        return "held", promised, last, "Held for customs clearance - documentation required"
    if name == "address":
        return "exception", promised, last, "Delivery attempted - incorrect address, undeliverable as addressed"
    return "held", promised, last, "Shipment on hold at depot"  # held


def _canonical(rng: random.Random, as_of: datetime) -> dict:
    name = rng.choices([s for s, _ in SCENARIOS], weights=[w for _, w in SCENARIOS])[0]
    status, promised, last, desc = _scenario(rng, as_of, name)
    origin, dest = rng.sample(CITIES, 2)
    return {
        "customer": rng.choice(CUSTOMERS), "origin": origin, "dest": dest, "status": status,
        "promised": promised, "last": last, "desc": desc,
        "kg": round(rng.uniform(2, 900), 1), "value": round(rng.lognormvariate(7.2, 1.1), 2),
    }


def _stale_copy(rng: random.Random, rec: dict) -> dict:
    """An older snapshot of the same shipment, as overlapping feeds produce."""
    old = dict(rec)
    old.update(status="in_transit", last=rec["last"] - _h(rng.uniform(6, 48)), desc="Departed origin facility")
    return old


# --- per-carrier renderers -------------------------------------------------------------

def _acme(rng, trk, r, flaw):
    tz = ZoneInfo("America/New_York")
    loc = lambda c: f"{c[0]} {c[1]}"
    code = {"delivered": "DLVD", "in_transit": "TRNS", "exception": "EXC", "held": "HOLD", "pending": "PEND"}[r["status"]]
    row = {
        "Tracking #": trk.lower() if rng.random() < 0.15 else trk,
        "Cust": r["customer"] + ("  " if rng.random() < 0.1 else ""),
        "From": loc(r["origin"]), "To": loc(r["dest"]), "Stat": code,
        "ETA": r["promised"].astimezone(tz).strftime("%m/%d/%Y"),
        "LastScan": r["last"].astimezone(tz).strftime("%m/%d/%Y %H:%M"),
        "Notes": r["desc"], "Wt (lb)": f"{r['kg'] / LB:.1f}", "Value": f"${r['value']:,.2f}",
    }
    return _apply_flaw(row, flaw, {"no_tracking": ("Tracking #", " "), "bad_date": ("LastScan", "13/45/2026 99:99"),
                                    "neg_weight": ("Wt (lb)", "-5.0"), "bad_status": ("Stat", "???")})


def _blue(rng, trk, r, flaw):
    to_ts = lambda d: int(d.timestamp() * (1000 if rng.random() < 0.1 else 1))
    code = {"delivered": "DL", "in_transit": "IT", "exception": "EX", "held": "HD", "pending": "PU"}[r["status"]]
    rec = {
        "trackingNumber": trk, "customerRef": r["customer"],
        "origin": {"city": r["origin"][0], "state": r["origin"][1]},
        "destination": {"city": r["dest"][0], "state": r["dest"][1]},
        "statusCode": code, "promisedDeliveryEpoch": to_ts(r["promised"]),
        "lastEvent": {"ts": to_ts(r["last"]), "text": r["desc"]},
        "weightKg": None if rng.random() < 0.05 else r["kg"], "insuredValueCents": int(r["value"] * 100),
    }
    if flaw == "no_tracking":
        rec["trackingNumber"] = ""
    elif flaw == "bad_date":
        rec["lastEvent"]["ts"] = "n/a"
    elif flaw == "neg_weight":
        rec["weightKg"] = -2
    elif flaw == "bad_status":
        rec["statusCode"] = "ZZ"
    return rec


def _coastal(rng, trk, r, flaw):
    tz = ZoneInfo("America/Los_Angeles")
    word = {"delivered": "Delivered", "in_transit": "In Transit", "exception": "Exception", "held": "On Hold",
            "pending": "Label Created"}[r["status"]]
    row = {
        "TRACKING": trk, "ACCOUNT": r["customer"],
        "ORIG": f"{r['origin'][0].upper()}, {r['origin'][1]}", "DEST": f"{r['dest'][0].upper()}, {r['dest'][1]}",
        "STATUS": word, "PROMISED": r["promised"].astimezone(tz).isoformat(timespec="seconds"),
        "LAST_SCAN": r["last"].astimezone(tz).isoformat(timespec="seconds"), "SCAN_TEXT": r["desc"],
        "KG": f"{r['kg']}", "USD": f"{r['value']:.2f}",
    }
    return _apply_flaw(row, flaw, {"no_tracking": ("TRACKING", ""), "bad_date": ("LAST_SCAN", "yesterday-ish"),
                                    "neg_weight": ("KG", "-3"), "bad_status": ("STATUS", "UNKNOWN")})


def _apply_flaw(row: dict, flaw, table: dict) -> dict:
    if flaw:
        key, value = table[flaw]
        row[key] = value
    return row


# --- public entry point ----------------------------------------------------------------

def generate(out_dir: str | Path, as_of: datetime, count: int = 360, seed: int = 7) -> dict:
    rng = random.Random(seed)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = as_of.strftime("%Y%m%d")

    renderers = {"acme": _acme, "blue": _blue, "coastal": _coastal}
    prefix = {"acme": "ACM", "blue": "BLU", "coastal": "CST"}
    buckets: dict[str, list] = {k: [] for k in renderers}

    for i in range(count):
        carrier = rng.choice(list(renderers))
        trk = f"{prefix[carrier]}{rng.randint(10**8, 10**9 - 1)}"
        rec = _canonical(rng, as_of)
        flaw = rng.choice(FLAWS) if rng.random() < 0.025 else None
        rows = [renderers[carrier](rng, trk, rec, flaw)]
        if rng.random() < 0.04:  # overlapping feed: an older snapshot of the same shipment
            stale = renderers[carrier](rng, trk, _stale_copy(rng, rec), None)
            rows.insert(rng.randint(0, 1), stale)  # may arrive before or after the newer row
        buckets[carrier].extend(rows)

    with open(out / f"acme_{stamp}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(buckets["acme"][0]))
        w.writeheader()
        w.writerows(buckets["acme"])
    with open(out / f"blueline_{stamp}.json", "w", encoding="utf-8") as fh:
        json.dump(buckets["blue"], fh)
    with open(out / f"coastal_{stamp}.psv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(buckets["coastal"][0]), delimiter="|")
        w.writeheader()
        w.writerows(buckets["coastal"])

    return {k: len(v) for k, v in buckets.items()}


def parse_as_of(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc).replace(microsecond=0)
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
