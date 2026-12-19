from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query

from . import __version__
from .config import load_config
from .ingest import ingest_dir
from .sample_data import parse_as_of
from .storage import connect
from .triage import make_summarizer, run_triage


def create_app(
    db_path: Optional[str] = None,
    data_dir: Optional[str] = None,
    as_of: Optional[datetime] = None,
    config: Optional[dict] = None,
) -> FastAPI:
    """App factory. All environment-specific settings are injectable, which keeps tests hermetic."""
    db_path = db_path or os.environ.get("SENTINEL_DB", "data/sentinel.db")
    data_dir = data_dir or os.environ.get("SENTINEL_DATA_DIR", "data/raw")
    cfg = config or load_config()
    fixed_as_of = as_of or (parse_as_of(os.environ["SENTINEL_AS_OF"]) if os.environ.get("SENTINEL_AS_OF") else None)

    def now() -> datetime:
        return fixed_as_of or datetime.now(timezone.utc)

    def get_conn():
        conn = connect(db_path)
        try:
            yield conn
        finally:
            conn.close()

    app = FastAPI(
        title="Shipment Sentinel",
        version=__version__,
        description="Normalizes multi-carrier shipment feeds and ranks delivery exceptions for operations teams.",
    )

    @app.get("/health")
    def health():
        return {"status": "ok", "version": __version__}

    @app.post("/ingest")
    def ingest(conn=Depends(get_conn)):
        """Load all carrier files from the data directory, then rebuild the work queue."""
        if not Path(data_dir).is_dir():
            raise HTTPException(status_code=400, detail=f"data directory not found: {data_dir}")
        report = ingest_dir(conn, data_dir, now())
        return {"ingest": report, "triage": run_triage(conn, now(), cfg, make_summarizer())}

    @app.get("/exceptions")
    def exceptions(
        priority: Optional[str] = Query(None, pattern="^P[123]$"),
        carrier: Optional[str] = None,
        customer: Optional[str] = None,
        limit: int = Query(50, ge=1, le=500),
        conn=Depends(get_conn),
    ):
        """The ops work queue, most urgent first."""
        where, args = [], []
        for col, val in (("priority", priority), ("carrier", carrier), ("customer", customer)):
            if val:
                where.append(f"{col} = ?")
                args.append(val)
        sql = "SELECT * FROM v_open_exceptions"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY priority_score DESC LIMIT ?"
        rows = [dict(r) for r in conn.execute(sql, (*args, limit))]
        for r in rows:
            r["flags"] = [
                f["code"] for f in conn.execute(
                    "SELECT code FROM exception_flags WHERE carrier = ? AND tracking_no = ? ORDER BY code",
                    (r["carrier"], r["tracking_no"]),
                )
            ]
        return {"count": len(rows), "items": rows}

    @app.get("/shipments/{carrier}/{tracking_no}")
    def shipment(carrier: str, tracking_no: str, conn=Depends(get_conn)):
        row = conn.execute(
            "SELECT * FROM shipments WHERE carrier = ? AND tracking_no = ?", (carrier, tracking_no.upper())
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="shipment not found")
        flags = [dict(f) for f in conn.execute(
            "SELECT code, detail FROM exception_flags WHERE carrier = ? AND tracking_no = ?",
            (carrier, row["tracking_no"]))]
        triage = conn.execute(
            "SELECT priority, priority_score, suggested_action, summary FROM triage WHERE carrier = ? AND tracking_no = ?",
            (carrier, row["tracking_no"])).fetchone()
        return {"shipment": dict(row), "flags": flags, "triage": dict(triage) if triage else None}

    @app.get("/stats")
    def stats(conn=Depends(get_conn)):
        q = lambda sql: [dict(r) for r in conn.execute(sql)]
        return {
            "carrier_scorecard": q("SELECT * FROM v_carrier_scorecard"),
            "customer_exposure": q("SELECT * FROM v_customer_exposure"),
            "flag_breakdown": q("SELECT * FROM v_flag_breakdown"),
            "queue_by_priority": q("SELECT priority, COUNT(*) AS n FROM triage GROUP BY priority ORDER BY priority"),
        }

    @app.get("/rejects")
    def rejects(limit: int = Query(50, ge=1, le=500), conn=Depends(get_conn)):
        """Quarantined rows and why. This is the data-quality conversation to have with each carrier."""
        rows = [dict(r) for r in conn.execute(
            "SELECT carrier, source_file, reason, raw_json FROM rejects ORDER BY id DESC LIMIT ?", (limit,))]
        return {"count": len(rows), "items": rows}

    return app


def app_factory() -> FastAPI:  # `uvicorn sentinel.api:app_factory --factory`
    return create_app()
