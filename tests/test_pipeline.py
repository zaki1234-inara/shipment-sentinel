from datetime import timedelta

from sentinel.ingest import ingest_dir
from sentinel.models import Shipment
from sentinel.storage import upsert_shipment
from sentinel.triage import run_triage


def make_shipment(**over):
    base = dict(
        carrier="blueline", tracking_no="BLU1", customer="Lumen Apparel", origin="Denver, CO",
        destination="Seattle, WA", status="in_transit", promised_at=None, last_event_at=None,
        last_event_desc="", weight_kg=1.0, declared_value_usd=10.0,
    )
    return Shipment(**{**base, **over})


def test_newest_scan_wins_regardless_of_arrival_order(conn, as_of):
    new = make_shipment(last_event_at=as_of, last_event_desc="Arrived at hub")
    old = make_shipment(last_event_at=as_of - timedelta(hours=12), last_event_desc="Departed origin")
    assert upsert_shipment(conn, new, "f.json", as_of) == "inserted"
    assert upsert_shipment(conn, old, "f.json", as_of) == "superseded"  # stale row arrives late
    assert conn.execute("SELECT last_event_desc FROM shipments").fetchone()[0] == "Arrived at hub"

    newer = make_shipment(last_event_at=as_of + timedelta(hours=1), status="delivered", last_event_desc="Delivered")
    assert upsert_shipment(conn, newer, "f.json", as_of) == "updated"
    assert conn.execute("SELECT status FROM shipments").fetchone()[0] == "delivered"


def test_every_input_row_is_accounted_for(conn, feeds, as_of):
    report = ingest_dir(conn, feeds, as_of)
    t = report["totals"]
    assert t["read"] == t["loaded"] + t["superseded"] + t["rejected"]
    assert len(report["files"]) == 3
    assert t["rejected"] > 0 and t["superseded"] > 0
    assert conn.execute("SELECT COUNT(*) FROM rejects").fetchone()[0] == t["rejected"]
    assert t["loaded"] == t["inserted"] + t["updated"]
    assert conn.execute("SELECT COUNT(*) FROM shipments").fetchone()[0] == t["inserted"]


def test_ingest_is_idempotent(conn, feeds, as_of):
    ingest_dir(conn, feeds, as_of)
    before = conn.execute("SELECT COUNT(*) FROM shipments").fetchone()[0]
    rejects_before = conn.execute("SELECT COUNT(*) FROM rejects").fetchone()[0]

    again = ingest_dir(conn, feeds, as_of)
    assert again["totals"]["loaded"] == 0  # nothing newer than what we already hold
    assert conn.execute("SELECT COUNT(*) FROM shipments").fetchone()[0] == before
    assert conn.execute("SELECT COUNT(*) FROM rejects").fetchone()[0] == rejects_before  # not duplicated


def test_one_corrupt_file_does_not_block_other_carriers(conn, feeds, as_of):
    (feeds / "blueline_20261215.json").write_text("{ this is not json", encoding="utf-8")
    report = ingest_dir(conn, feeds, as_of)
    by_carrier = {f["carrier"]: f for f in report["files"]}
    assert by_carrier["acme_freight"]["loaded"] > 0 and by_carrier["coastal_express"]["loaded"] > 0
    reason = conn.execute("SELECT reason FROM rejects WHERE carrier = 'blueline'").fetchone()[0]
    assert reason.startswith("unreadable file")


def test_triage_builds_a_sorted_queue_and_is_deterministic(conn, feeds, as_of, cfg):
    ingest_dir(conn, feeds, as_of)
    first = run_triage(conn, as_of, cfg)
    queue1 = conn.execute("SELECT tracking_no, priority_score FROM v_open_exceptions").fetchall()
    second = run_triage(conn, as_of, cfg)  # rebuild must not duplicate rows
    queue2 = conn.execute("SELECT tracking_no, priority_score FROM v_open_exceptions").fetchall()

    assert first == second and first["flagged"] == len(queue1) > 0
    assert [tuple(r) for r in queue1] == [tuple(r) for r in queue2]
    scores = [r["priority_score"] for r in queue1]
    assert scores == sorted(scores, reverse=True)
    assert first["P1"] > 0 and first["P2"] > 0 and first["P3"] > 0
    assert conn.execute("SELECT COUNT(*) FROM triage t LEFT JOIN exception_flags f "
                        "USING (carrier, tracking_no) WHERE f.code IS NULL").fetchone()[0] == 0


def test_sql_views_answer_business_questions(conn, feeds, as_of, cfg):
    ingest_dir(conn, feeds, as_of)
    run_triage(conn, as_of, cfg)
    card = {r["carrier"]: r for r in conn.execute("SELECT * FROM v_carrier_scorecard")}
    assert set(card) == {"acme_freight", "blueline", "coastal_express"}
    assert all(0 <= r["on_time_pct"] <= 100 for r in card.values())
    exposure = conn.execute("SELECT * FROM v_customer_exposure").fetchall()
    values = [r["value_at_risk_usd"] for r in exposure]
    assert values == sorted(values, reverse=True) and values[0] > 0
