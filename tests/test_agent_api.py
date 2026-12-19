import pytest
from fastapi.testclient import TestClient

from sentinel.api import create_app


class RecordingMailer:
    def __init__(self):
        self.sent = []

    def send(self, to, subject, body):
        self.sent.append((to, subject))


@pytest.fixture
def mailer():
    return RecordingMailer()


@pytest.fixture
def client(tmp_path, feeds, as_of, cfg, mailer, monkeypatch):
    monkeypatch.delenv("SENTINEL_AGENT", raising=False)
    app = create_app(db_path=str(tmp_path / "agent.db"), data_dir=str(feeds), as_of=as_of, config=cfg, mailer=mailer)
    c = TestClient(app)
    c.post("/ingest")
    return c


def top_items(client, n=2):
    return client.get("/exceptions", params={"limit": n}).json()["items"][:n]


def test_investigate_then_approve_flow(client, mailer):
    top = top_items(client, 1)[0]
    r = client.post(f"/investigate/{top['carrier']}/{top['tracking_no']}")
    assert r.status_code == 200
    out = r.json()
    assert out["status"] == "complete" and out["report"]["needs_human"] in (True, False)

    pending = client.get("/drafts", params={"status": "pending"}).json()
    assert pending["count"] == 1 and mailer.sent == []  # proposing a draft sends nothing

    draft_id = pending["items"][0]["id"]
    approved = client.post(f"/drafts/{draft_id}/approve")
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    assert len(mailer.sent) == 1
    assert client.post(f"/drafts/{draft_id}/approve").status_code == 409
    assert client.post(f"/drafts/{draft_id}/reject").status_code == 409
    assert len(mailer.sent) == 1


def test_reject_flow_sends_nothing(client, mailer):
    top = top_items(client, 1)[0]
    client.post(f"/investigate/{top['carrier']}/{top['tracking_no']}")
    draft_id = client.get("/drafts").json()["items"][0]["id"]
    assert client.post(f"/drafts/{draft_id}/reject").json()["status"] == "rejected"
    assert mailer.sent == []
    assert client.get("/drafts", params={"status": "pending"}).json()["count"] == 0


def test_case_endpoint_exposes_the_audit_trail(client):
    top = top_items(client, 1)[0]
    case_id = client.post(f"/investigate/{top['carrier']}/{top['tracking_no']}").json()["case_id"]
    case = client.get(f"/cases/{case_id}").json()
    assert case["status"] == "complete" and case["report"]["evidence"]
    tool_names = [b["name"] for m in case["transcript"]["messages"] if isinstance(m["content"], list)
                  for b in m["content"] if b["type"] == "tool_use"]
    assert tool_names[0] == "get_shipment" and tool_names[-1] == "submit_case_report"
    assert client.get("/cases/9999").status_code == 404


def test_error_paths(client):
    assert client.post("/investigate/blueline/NOT-A-SHIPMENT").status_code == 404
    assert client.post("/drafts/999/approve").status_code == 404
    assert client.get("/drafts", params={"status": "sent"}).status_code == 422


def test_live_mode_without_a_key_is_a_clear_503(client, monkeypatch):
    monkeypatch.setenv("SENTINEL_AGENT", "live")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    top = top_items(client, 1)[0]
    r = client.post(f"/investigate/{top['carrier']}/{top['tracking_no']}")
    assert r.status_code == 503 and "ANTHROPIC_API_KEY" in r.json()["detail"]
