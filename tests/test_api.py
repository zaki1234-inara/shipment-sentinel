import pytest
from fastapi.testclient import TestClient

from sentinel.api import create_app


@pytest.fixture
def client(tmp_path, feeds, as_of, cfg):
    app = create_app(db_path=str(tmp_path / "api.db"), data_dir=str(feeds), as_of=as_of, config=cfg)
    return TestClient(app)


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_ingest_then_query_the_queue(client):
    r = client.post("/ingest")
    assert r.status_code == 200
    body = r.json()
    assert body["ingest"]["totals"]["rejected"] > 0
    assert body["triage"]["flagged"] > 0

    items = client.get("/exceptions", params={"limit": 500}).json()["items"]
    scores = [i["priority_score"] for i in items]
    assert scores == sorted(scores, reverse=True)
    assert all(i["flags"] for i in items)

    p1 = client.get("/exceptions", params={"priority": "P1"}).json()["items"]
    assert p1 and all(i["priority"] == "P1" for i in p1)


def test_filters_and_validation(client):
    client.post("/ingest")
    assert client.get("/exceptions", params={"priority": "P9"}).status_code == 422
    assert client.get("/exceptions", params={"limit": 0}).status_code == 422
    only = client.get("/exceptions", params={"carrier": "blueline", "limit": 500}).json()["items"]
    assert only and {i["carrier"] for i in only} == {"blueline"}


def test_shipment_detail_and_404(client):
    client.post("/ingest")
    top = client.get("/exceptions", params={"limit": 1}).json()["items"][0]
    detail = client.get(f"/shipments/{top['carrier']}/{top['tracking_no'].lower()}")
    assert detail.status_code == 200
    d = detail.json()
    assert d["triage"]["priority"] == top["priority"] and d["flags"]
    assert client.get("/shipments/blueline/DOES-NOT-EXIST").status_code == 404


def test_stats_and_rejects(client):
    client.post("/ingest")
    stats = client.get("/stats").json()
    assert {r["carrier"] for r in stats["carrier_scorecard"]} == {"acme_freight", "blueline", "coastal_express"}
    assert stats["queue_by_priority"] and stats["customer_exposure"]
    rejects = client.get("/rejects").json()
    assert rejects["count"] > 0
    assert all(r["reason"] for r in rejects["items"])


def test_ingest_with_missing_data_dir_is_a_clear_400(tmp_path, as_of, cfg):
    app = create_app(db_path=str(tmp_path / "x.db"), data_dir=str(tmp_path / "nope"), as_of=as_of, config=cfg)
    r = TestClient(app).post("/ingest")
    assert r.status_code == 400 and "not found" in r.json()["detail"]
