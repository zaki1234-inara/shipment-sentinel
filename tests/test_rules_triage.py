from types import SimpleNamespace

from sentinel.rules import detect
from sentinel.triage import LLMSummarizer, TemplateSummarizer, bucket, next_action, score


def row(**over):
    base = {
        "carrier": "blueline", "tracking_no": "BLU1", "customer": "Lumen Apparel", "origin": "Denver, CO",
        "destination": "Seattle, WA", "status": "in_transit", "promised_at": "2026-12-20T00:00:00Z",
        "last_event_at": "2026-12-15T06:00:00Z", "last_event_desc": "Arrived at regional hub",
        "declared_value_usd": 500.0,
    }
    return {**base, **over}


def codes(r, as_of, cfg):
    return {f.code for f in detect(r, as_of, cfg)}


def test_delivered_shipments_never_flag(as_of, cfg):
    assert detect(row(status="delivered", last_event_desc="Package damaged"), as_of, cfg) == []


def test_healthy_in_transit_shipment_has_no_flags(as_of, cfg):
    assert codes(row(), as_of, cfg) == set()


def test_text_rules(as_of, cfg):
    assert "DAMAGE" in codes(row(last_event_desc="Package damaged - crushed corner"), as_of, cfg)
    assert "LOST" in codes(row(last_event_desc="Unable to locate package"), as_of, cfg)
    assert "ADDRESS" in codes(row(last_event_desc="Delivery attempted - incorrect address"), as_of, cfg)


def test_late_and_stalled_use_the_reference_time(as_of, cfg):
    assert "LATE" in codes(row(promised_at="2026-12-14T00:00:00Z"), as_of, cfg)
    assert "LATE" not in codes(row(promised_at="2026-12-16T00:00:00Z"), as_of, cfg)
    assert "STALLED" in codes(row(last_event_at="2026-12-12T00:00:00Z"), as_of, cfg)
    assert "STALLED" not in codes(row(last_event_at="2026-12-14T00:00:00Z"), as_of, cfg)  # 36h < 48h threshold


def test_customs_hold_is_not_double_reported_as_generic_hold(as_of, cfg):
    found = codes(row(status="held", last_event_desc="Held for customs clearance"), as_of, cfg)
    assert "CUSTOMS" in found and "HELD" not in found
    assert "HELD" in codes(row(status="held", last_event_desc="On hold at depot"), as_of, cfg)


def test_lost_outranks_late_and_value_and_tier_raise_priority(as_of, cfg):
    lost = row(last_event_desc="Unable to locate package")
    late = row(promised_at="2026-12-14T12:00:00Z")
    s_lost = score(lost, detect(lost, as_of, cfg), as_of, cfg)
    s_late = score(late, detect(late, as_of, cfg), as_of, cfg)
    assert s_lost > s_late

    pricey = {**late, "declared_value_usd": 50000.0}
    platinum = {**late, "customer": "Northgate Medical Supply"}
    assert score(pricey, detect(pricey, as_of, cfg), as_of, cfg) > s_late
    assert score(platinum, detect(platinum, as_of, cfg), as_of, cfg) > s_late


def test_more_days_late_means_higher_score(as_of, cfg):
    a, b = row(promised_at="2026-12-14T12:00:00Z"), row(promised_at="2026-12-10T12:00:00Z")
    assert score(b, detect(b, as_of, cfg), as_of, cfg) > score(a, detect(a, as_of, cfg), as_of, cfg)


def test_buckets_and_actions(as_of, cfg):
    assert bucket(cfg["thresholds"]["P1"], cfg) == "P1"
    assert bucket(cfg["thresholds"]["P2"], cfg) == "P2"
    assert bucket(cfg["thresholds"]["P2"] - 0.1, cfg) == "P3"
    r = row(last_event_desc="Unable to locate package", promised_at="2026-12-14T00:00:00Z")
    assert "loss claim" in next_action(detect(r, as_of, cfg), cfg)


class FakeClient:
    def __init__(self, text="Brief.", fail=False):
        self.calls, self.fail, self.text = 0, fail, text
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls += 1
        if self.fail:
            raise RuntimeError("network down")
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=self.text)])


def test_llm_summarizer_only_spends_tokens_on_p1_and_falls_back_on_error(as_of, cfg):
    r = row(last_event_desc="Unable to locate package")
    flags = detect(r, as_of, cfg)
    action = next_action(flags, cfg)
    baseline = TemplateSummarizer().summarize(r, flags, action, "P1", as_of)

    ok = FakeClient("Two-sentence brief.")
    s = LLMSummarizer(ok, "test-model")
    assert s.summarize(r, flags, action, "P1", as_of) == "Two-sentence brief."
    assert s.summarize(r, flags, action, "P3", as_of) == baseline
    assert ok.calls == 1  # the P3 item never touched the model

    broken = LLMSummarizer(FakeClient(fail=True), "test-model")
    assert broken.summarize(r, flags, action, "P1", as_of) == baseline
