"""The agent loop: model proposes tool calls, code executes them under guardrails, repeat.

Properties worth knowing:
* Bounded: at most `max_steps` model turns, so a confused model cannot loop forever.
* Auditable: the full conversation (every tool call and result) is saved with the case.
* Failure-tolerant: a bad tool call comes back to the model as an error result; a model or
  network failure ends the case with status 'error' and a message, never a crash.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime

from ..timeutil import iso
from .models import AgentModel
from .prompts import SYSTEM_PROMPT, first_message
from .tools import TOOL_SCHEMAS, ToolContext, execute

log = logging.getLogger(__name__)
DEFAULT_MAX_STEPS = 8


def run_investigation(conn, carrier: str, tracking_no: str, model: AgentModel, as_of: datetime, cfg: dict,
                      max_steps: int = DEFAULT_MAX_STEPS) -> dict:
    tracking_no = tracking_no.upper()
    flagged = conn.execute("SELECT 1 FROM triage WHERE carrier = ? AND tracking_no = ?",
                           (carrier, tracking_no)).fetchone()
    if flagged is None:
        raise ValueError(f"{carrier}/{tracking_no} is not in the exception queue; nothing to investigate")

    case_id = conn.execute(
        "INSERT INTO agent_cases (carrier, tracking_no, created_at, model, status) VALUES (?, ?, ?, ?, 'running')",
        (carrier, tracking_no, iso(as_of), model.name)).lastrowid
    conn.commit()

    ctx = ToolContext(conn, case_id, carrier, tracking_no, as_of, cfg)
    messages = [{"role": "user", "content": first_message(carrier, tracking_no)}]
    status, report, steps, error = "max_steps_exceeded", None, 0, None

    try:
        for steps in range(1, max_steps + 1):
            blocks, _ = model.create(SYSTEM_PROMPT, messages, TOOL_SCHEMAS)
            messages.append({"role": "assistant", "content": blocks})
            calls = [b for b in blocks if b["type"] == "tool_use"]
            if not calls:
                status = "ended_without_report"
                break

            results, finished = [], False
            for call in calls:
                result, is_error, terminal = execute(ctx, call["name"], call["input"])
                results.append({"type": "tool_result", "tool_use_id": call["id"],
                                "content": json.dumps(result, default=str), "is_error": is_error})
                if terminal and not is_error:
                    report, finished = result, True
            messages.append({"role": "user", "content": results})
            if finished:
                status = "complete"
                break
    except Exception as exc:  # model/network failure: record it, don't crash the caller
        log.exception("investigation %s failed", case_id)
        status, error = "error", f"{type(exc).__name__}: {exc}"

    drafts = [dict(r) for r in conn.execute(
        "SELECT id, to_contact, subject, status FROM agent_drafts WHERE case_id = ?", (case_id,))]
    conn.execute("UPDATE agent_cases SET status = ?, steps = ?, report_json = ?, transcript_json = ? WHERE id = ?",
                 (status, steps, json.dumps(report) if report else None,
                  json.dumps({"messages": messages, "error": error}, default=str), case_id))
    conn.commit()
    return {"case_id": case_id, "status": status, "steps": steps, "report": report, "drafts": drafts, "error": error}
