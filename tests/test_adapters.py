import json
from datetime import datetime, timezone

import pytest

from sentinel.adapters import AcmeFreight, BlueLine, CoastalExpress


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


ACME_HEADER = "Tracking #,Cust,From,To,Stat,ETA,LastScan,Notes,Wt (lb),Value\n"


def write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_acme_normalizes_units_case_and_timezones(tmp_path):
    p = write(tmp_path, "acme_1.csv", ACME_HEADER +
              'acm123,Northgate Medical Supply  ,Charlotte NC,Dallas TX,TRNS,12/16/2026,12/14/2026 09:30,Departed,22.0,"$1,234.50"\n')
    (row,) = list(AcmeFreight().parse(p))
    s = row.shipment
    assert row.error is None
    assert s.tracking_no == "ACM123"
    assert s.customer == "Northgate Medical Supply"
    assert (s.origin, s.destination) == ("Charlotte, NC", "Dallas, TX")
    assert s.status == "in_transit"
    assert s.weight_kg == pytest.approx(9.979, abs=0.001)
    assert s.declared_value_usd == 1234.50
    # Date-only ETA = end of that Eastern day (23:59 EST = 04:59 UTC next day).
    assert s.promised_at == utc(2026, 12, 17, 4, 59)
    assert s.last_event_at == utc(2026, 12, 14, 14, 30)


def test_acme_rejects_bad_rows_with_reasons(tmp_path):
    p = write(tmp_path, "acme_2.csv", ACME_HEADER +
              " ,Cust,Charlotte NC,Dallas TX,TRNS,12/16/2026,12/14/2026 09:30,x,1,$1\n"
              "ACM9,Cust,Charlotte NC,Dallas TX,???,12/16/2026,12/14/2026 09:30,x,1,$1\n"
              "ACM8,Cust,Charlotte NC,Dallas TX,TRNS,12/16/2026,13/45/2026 99:99,x,1,$1\n"
              "ACM7,Cust,Charlotte NC,Dallas TX,TRNS,12/16/2026,12/14/2026 09:30,x,-5,$1\n")
    errors = [r.error for r in AcmeFreight().parse(p)]
    assert [bool(e) for e in errors] == [True] * 4
    assert "missing tracking" in errors[0]
    assert "unknown status" in errors[1]
    assert "unparseable datetime" in errors[2]
    assert "negative" in errors[3]


def test_blueline_handles_epoch_seconds_and_milliseconds(tmp_path):
    base = {
        "trackingNumber": "blu1", "customerRef": "Lumen Apparel", "origin": {"city": "Denver", "state": "co"},
        "destination": {"city": "Seattle", "state": "WA"}, "statusCode": "EX",
        "weightKg": 12.5, "insuredValueCents": 129900,
    }
    secs = {**base, "promisedDeliveryEpoch": 1765800000, "lastEvent": {"ts": 1765790000, "text": "Damaged"}}
    millis = {**base, "promisedDeliveryEpoch": 1765800000000, "lastEvent": {"ts": 1765790000000, "text": "Damaged"}}
    p = write(tmp_path, "blueline_1.json", json.dumps([secs, millis]))
    a, b = (r.shipment for r in BlueLine().parse(p))
    assert a.promised_at == b.promised_at and a.last_event_at == b.last_event_at
    assert a.origin == "Denver, CO" and a.status == "exception"
    assert a.declared_value_usd == 1299.0


def test_blueline_rejects_non_array_file(tmp_path):
    p = write(tmp_path, "blueline_2.json", '{"not": "an array"}')
    with pytest.raises(ValueError):
        list(BlueLine().parse(p))


def test_coastal_converts_offsets_to_utc(tmp_path):
    header = "TRACKING|ACCOUNT|ORIG|DEST|STATUS|PROMISED|LAST_SCAN|SCAN_TEXT|KG|USD\n"
    p = write(tmp_path, "coastal_1.psv", header +
              "CST1|Alder Robotics|CHARLOTTE, NC|SEATTLE, WA|On Hold|2026-12-16T09:00:00-08:00|"
              "2026-12-14T09:30:00-08:00|Held for customs|40.2|980.00\n")
    (row,) = list(CoastalExpress().parse(p))
    s = row.shipment
    assert s.origin == "Charlotte, NC"
    assert s.status == "held"
    assert s.promised_at == utc(2026, 12, 16, 17, 0)
    assert s.last_event_at == utc(2026, 12, 14, 17, 30)
