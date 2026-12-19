from __future__ import annotations

import argparse
import logging
import os
import sys

from .config import load_config
from .ingest import ingest_dir
from .sample_data import generate, parse_as_of
from .storage import connect
from .triage import make_summarizer, run_triage

DEFAULT_DB = os.environ.get("SENTINEL_DB", "data/sentinel.db")
DEFAULT_DIR = os.environ.get("SENTINEL_DATA_DIR", "data/raw")


def cmd_generate(a) -> int:
    counts = generate(a.out, parse_as_of(a.as_of), a.count, a.seed)
    print(f"Wrote sample feeds to {a.out}: " + ", ".join(f"{k}={v} rows" for k, v in counts.items()))
    return 0


def cmd_run(a) -> int:
    as_of = parse_as_of(a.as_of)
    conn = connect(a.db)
    report = ingest_dir(conn, a.data_dir, as_of)
    for f in report["files"]:
        print(f"  {f['file']:<26} read={f['read']:<4} loaded={f['loaded']:<4} "
              f"superseded={f['superseded']:<3} rejected={f['rejected']}")
    t = report["totals"]
    print(f"Ingested: {t['loaded']} loaded, {t['superseded']} superseded, {t['rejected']} quarantined "
          f"of {t['read']} rows")
    result = run_triage(conn, as_of, load_config(), make_summarizer())
    print(f"Triage: {result['flagged']} flagged of {result['evaluated']} open shipments "
          f"(P1={result['P1']}, P2={result['P2']}, P3={result['P3']})")
    return 0


def cmd_report(a) -> int:
    conn = connect(a.db)
    rows = conn.execute("SELECT * FROM v_open_exceptions LIMIT ?", (a.top,)).fetchall()
    if not rows:
        print("Work queue is empty. Run `python -m sentinel run` first.")
        return 1
    print(f"\nTop {len(rows)} exceptions\n" + "-" * 78)
    for r in rows:
        value = f"${r['declared_value_usd']:,.0f}" if r["declared_value_usd"] else "n/a"
        print(f"[{r['priority']}] {r['priority_score']:>5}  {r['customer']:<26} {r['carrier']:<16} {r['tracking_no']}")
        print(f"        {r['origin']} -> {r['destination']}   value {value}")
        print(f"        {r['suggested_action']}")
    print("\nCarrier scorecard\n" + "-" * 78)
    for r in conn.execute("SELECT * FROM v_carrier_scorecard"):
        print(f"  {r['carrier']:<16} shipments={r['shipments']:<4} on-time={r['on_time_pct']}%  "
              f"flagged={r['flagged']} ({r['flagged_pct']}%)")
    return 0


def cmd_investigate(a) -> int:
    from .agent import make_model, run_investigation

    as_of = parse_as_of(a.as_of)
    conn = connect(a.db)
    if a.target:
        carrier, _, tracking = a.target.partition("/")
    else:
        top = conn.execute("SELECT carrier, tracking_no FROM v_open_exceptions LIMIT 1").fetchone()
        if top is None:
            print("Work queue is empty. Run `python -m sentinel run` first.")
            return 1
        carrier, tracking = top["carrier"], top["tracking_no"]
    try:
        model = make_model(a.mode)
        out = run_investigation(conn, carrier, tracking, model, as_of, load_config())
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}")
        return 1
    print(f"Case {out['case_id']}: {carrier}/{tracking.upper()}  model={model.name}  "
          f"status={out['status']}  steps={out['steps']}")
    if out["error"]:
        print(f"  error: {out['error']}")
    r = out["report"]
    if r:
        print(f"\n{r['summary']}\nLikely cause: {r['likely_cause']}")
        print("Evidence:\n" + "\n".join(f"  - {e}" for e in r["evidence"]))
        print("Recommended:\n" + "\n".join(f"  - {x}" for x in r["recommended_actions"]))
        print(f"Confidence: {r['confidence']}   Needs human: {'yes' if r['needs_human'] else 'no'}")
    for d in out["drafts"]:
        print(f"\nDraft #{d['id']} to {d['to_contact']} is {d['status'].upper()} (not sent). "
              f"Review: `python -m sentinel drafts`, then `approve {d['id']}` or `reject {d['id']}`.")
    return 0 if out["status"] == "complete" else 1


def cmd_drafts(a) -> int:
    from .agent import list_drafts

    drafts = list_drafts(connect(a.db), a.status)
    if not drafts:
        print("No drafts.")
        return 0
    for d in drafts:
        print(f"#{d['id']} [{d['status']}] to {d['to_contact']}\n  Subject: {d['subject']}")
        print("  " + d["body"].replace("\n", "\n  ") + "\n")
    return 0


def cmd_decide(a, approve: bool) -> int:
    from .agent import decide

    try:
        out = decide(connect(a.db), a.draft_id, approve, parse_as_of(None))
    except (LookupError, ValueError) as exc:
        print(f"error: {exc}")
        return 1
    note = " (simulated send: no email integration is configured)" if approve else ""
    print(f"Draft {out['draft_id']} {out['status']} -> {out['to']}{note}")
    return 0


def cmd_serve(a) -> int:
    import uvicorn

    uvicorn.run("sentinel.api:app_factory", factory=True, host=a.host, port=a.port)
    return 0


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="sentinel", description="Multi-carrier shipment exception triage")
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="write messy sample carrier feeds")
    g.add_argument("--out", default=DEFAULT_DIR)
    g.add_argument("--as-of", help="reference time, ISO-8601 (default: now)")
    g.add_argument("--count", type=int, default=360)
    g.add_argument("--seed", type=int, default=7)
    g.set_defaults(fn=cmd_generate)

    r = sub.add_parser("run", help="ingest feeds and rebuild the work queue")
    r.add_argument("--db", default=DEFAULT_DB)
    r.add_argument("--data-dir", default=DEFAULT_DIR)
    r.add_argument("--as-of")
    r.set_defaults(fn=cmd_run)

    t = sub.add_parser("report", help="print the top of the work queue")
    t.add_argument("--db", default=DEFAULT_DB)
    t.add_argument("--top", type=int, default=10)
    t.set_defaults(fn=cmd_report)

    s = sub.add_parser("serve", help="start the HTTP API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.set_defaults(fn=cmd_serve)

    i = sub.add_parser("investigate", help="run the investigation agent on a flagged shipment")
    i.add_argument("target", nargs="?", help="carrier/TRACKING_NO (default: top of the work queue)")
    i.add_argument("--db", default=DEFAULT_DB)
    i.add_argument("--as-of")
    i.add_argument("--mode", choices=["scripted", "live"], help="scripted (offline, default) or live (needs API key)")
    i.set_defaults(fn=cmd_investigate)

    dl = sub.add_parser("drafts", help="list drafts the agent proposed")
    dl.add_argument("--db", default=DEFAULT_DB)
    dl.add_argument("--status", choices=["pending", "approved", "rejected"])
    dl.set_defaults(fn=cmd_drafts)

    for name, flag in (("approve", True), ("reject", False)):
        d = sub.add_parser(name, help=f"{name} a pending draft")
        d.add_argument("draft_id", type=int)
        d.add_argument("--db", default=DEFAULT_DB)
        d.set_defaults(fn=lambda a, flag=flag: cmd_decide(a, flag))

    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
