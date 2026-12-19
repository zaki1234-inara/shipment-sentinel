"""Model backends for the investigation agent.

Both backends speak the same minimal interface, so the loop, the tools and the guardrails are
identical whichever one is plugged in:

    create(system, messages, tools) -> (content_blocks, stop_reason)

* ScriptedModel: a deterministic, offline stand-in. It is NOT a language model. It follows a fixed
  investigation plan so the whole agent (tool loop, audit trail, approval flow) can be demoed and
  tested without an API key or network access.
* AnthropicModel: the real thing, via the Anthropic Messages API tool-use protocol.
"""

from __future__ import annotations

import json
import os
import re
from typing import Protocol

# Most to least severe. The scripted plan uses this to pick the lead finding.
SEVERITY = ["LOST", "DAMAGE", "CUSTOMS", "ADDRESS", "HELD", "LATE", "STALLED"]
EXPLICIT = {"LOST", "DAMAGE", "CUSTOMS", "ADDRESS"}  # the carrier's own scan text states the problem

CAUSE = {
    "LOST": "The carrier's last scan says the package cannot be located at a facility.",
    "DAMAGE": "The carrier's last scan reports the package as damaged.",
    "CUSTOMS": "The shipment appears to be held at customs pending documentation.",
    "ADDRESS": "Delivery failed because the address on file looks incorrect or undeliverable.",
    "HELD": "The carrier reports a hold but gives no reason in its scan data.",
    "LATE": "The shipment is past its promised date and the carrier gives no cause in its scan data.",
    "STALLED": "There has been no carrier scan for an extended period, so the shipment may be stuck.",
}
ASK = {
    "LOST": "Please open a trace and confirm the last known location. We may need to file a loss claim.",
    "DAMAGE": "Please send photos and the damage report, and confirm how to start a claim.",
    "CUSTOMS": "Please tell us which customs documents are missing and when the shipment can be released.",
    "ADDRESS": "Please confirm the address you have on file and arrange a re-delivery attempt.",
    "HELD": "Please tell us why the shipment is on hold and the expected release date.",
    "LATE": "Please provide a revised delivery ETA.",
    "STALLED": "Please trace the shipment: there has been no scan activity for an extended period.",
}


class AgentModel(Protocol):
    name: str

    def create(self, system: str, messages: list, tools: list) -> tuple[list, str]: ...


# --- helpers to read the conversation ----------------------------------------------------

def _target(messages: list) -> tuple[str, str]:
    text = messages[0]["content"]
    m = re.search(r"carrier=(\S+) tracking_no=(\S+)", text if isinstance(text, str) else "")
    if not m:
        raise ValueError("scripted model could not find the shipment in the first message")
    return m.group(1), m.group(2)


def _history(messages: list) -> tuple[set, dict]:
    """-> (names of tools already attempted, name -> parsed successful result)."""
    id_to_name, attempted, results = {}, set(), {}
    for msg in messages[1:]:
        if not isinstance(msg["content"], list):
            continue
        for block in msg["content"]:
            if block["type"] == "tool_use":
                id_to_name[block["id"]] = block["name"]
                attempted.add(block["name"])
            elif block["type"] == "tool_result" and not block.get("is_error"):
                results[id_to_name[block["tool_use_id"]]] = json.loads(block["content"])
    return attempted, results


class ScriptedModel:
    name = "scripted-offline"

    def create(self, system, messages, tools):
        carrier, tracking = _target(messages)
        attempted, got = _history(messages)
        shipment = got.get("get_shipment", {}).get("shipment")

        def call(tool, **args):
            n = sum(1 for m in messages if m["role"] == "assistant") + 1
            note = {"get_shipment": "Reading the shipment, its flags and score.",
                    "get_customer_sla": "Checking the customer's tier and exposure.",
                    "get_carrier_stats": "Checking the carrier's track record.",
                    "get_customer_shipments": "Looking for patterns in this customer's other exceptions.",
                    "draft_carrier_email": "Drafting a carrier email for human approval.",
                    "submit_case_report": "Writing up the case."}[tool]
            return [{"type": "text", "text": note},
                    {"type": "tool_use", "id": f"call_{n}", "name": tool, "input": args}], "tool_use"

        if "get_shipment" not in attempted:
            return call("get_shipment", carrier=carrier, tracking_no=tracking)
        if shipment is None:  # lookup failed: be honest and hand it to a person
            return call("submit_case_report", summary="The shipment could not be read, so no analysis was possible.",
                        likely_cause="Unknown.", evidence=["get_shipment returned an error."],
                        recommended_actions=["Check the shipment identifiers and re-run."],
                        confidence="low", needs_human=True)
        customer = shipment["customer"]
        if "get_customer_sla" not in attempted:
            return call("get_customer_sla", customer=customer)
        if "get_carrier_stats" not in attempted:
            return call("get_carrier_stats", carrier=carrier)
        if "get_customer_shipments" not in attempted:
            return call("get_customer_shipments", customer=customer)

        detail = got["get_shipment"]
        flags = [f["code"] for f in detail["flags"]]
        lead = next((c for c in SEVERITY if c in flags), None)
        triage = detail["triage"] or {}
        priority = triage.get("priority", "P3")

        if priority in ("P1", "P2") and lead and "draft_carrier_email" not in attempted:
            lines = [
                "Hello,", "",
                f"We are following up on shipment {tracking} ({shipment['origin']} to {shipment['destination']}) "
                f"for our customer {customer}.",
                f"Current status in your feed: {shipment['status']}.",
            ]
            if shipment["last_event_desc"]:
                lines.append(f'Last scan: "{shipment["last_event_desc"]}"')
            if shipment["promised_at"]:
                lines.append(f"Promised delivery: {shipment['promised_at']}")
            lines += ["", ASK[lead], "", "Thank you,", "Operations"]
            return call("draft_carrier_email", carrier=carrier, tracking_no=tracking,
                        subject=f"Action needed on shipment {tracking}", body="\n".join(lines))

        sla = got.get("get_customer_sla", {})
        stats = got.get("get_carrier_stats", {}).get("scorecard", {})
        others = got.get("get_customer_shipments", {}).get("flagged_shipments", [])
        exposure = sla.get("current_exposure", {})
        value = shipment["declared_value_usd"] or 0
        evidence = [f"{f['code']}: {f['detail']}" for f in detail["flags"]]
        if stats:
            on_time = f"{stats['on_time_pct']}%" if stats.get("on_time_pct") is not None else "n/a"
            evidence.append(f"{carrier} on-time rate is {on_time} on delivered shipments; "
                            f"{stats.get('flagged_pct')}% of its shipments are currently flagged.")
        evidence.append(f"{customer} is a {sla.get('tier')} customer with {exposure.get('flagged_shipments', 0)} "
                        f"flagged shipments and ${exposure.get('value_at_risk_usd', 0):,.0f} at risk.")
        if len(others) > 1:
            evidence.append(f"{len(others) - 1} other flagged shipment(s) for this customer.")
        actions = [triage["suggested_action"]] if triage.get("suggested_action") else ["Review manually."]
        if "draft_carrier_email" in attempted:
            actions.append("Review and approve or reject the drafted carrier email.")
        return call(
            "submit_case_report",
            summary=(f"{customer}'s {carrier} shipment {tracking} ({shipment['origin']} to {shipment['destination']}) "
                     f"is {priority} (score {triage.get('priority_score')}) with flag(s): {', '.join(flags) or 'none'}."),
            likely_cause=CAUSE.get(lead, "No flag explains the problem."),
            evidence=evidence, recommended_actions=actions,
            confidence="high" if lead in EXPLICIT else "medium",
            needs_human=priority == "P1" or value >= 10000 or sla.get("tier") == "platinum",
        )


class AnthropicModel:
    """Real model backend. `client` is anything shaped like `anthropic.Anthropic()`."""

    def __init__(self, client, model: str, max_tokens: int = 1500):
        self.client, self.model, self.max_tokens = client, model, max_tokens
        self.name = model

    def create(self, system, messages, tools):
        resp = self.client.messages.create(
            model=self.model, max_tokens=self.max_tokens, system=system, messages=messages, tools=tools)
        blocks = []
        for b in resp.content:
            if b.type == "text":
                blocks.append({"type": "text", "text": b.text})
            elif b.type == "tool_use":
                blocks.append({"type": "tool_use", "id": b.id, "name": b.name, "input": dict(b.input)})
        return blocks, resp.stop_reason


def make_model(mode: str | None = None) -> AgentModel:
    """Default is the offline scripted model. SENTINEL_AGENT=live opts in to a real model and fails loudly
    (rather than silently falling back) if it can't be set up."""
    mode = mode or os.environ.get("SENTINEL_AGENT", "scripted")
    if mode == "scripted":
        return ScriptedModel()
    if mode == "live":
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise RuntimeError("live agent mode needs ANTHROPIC_API_KEY")
        try:
            import anthropic  # type: ignore
        except ImportError as exc:
            raise RuntimeError("live agent mode needs the 'anthropic' package (pip install anthropic)") from exc
        return AnthropicModel(anthropic.Anthropic(), os.environ.get("SENTINEL_AGENT_MODEL", "claude-sonnet-5-5"))
    raise ValueError(f"unknown agent mode: {mode!r} (use 'scripted' or 'live')")
