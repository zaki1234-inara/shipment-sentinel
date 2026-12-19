# Shipment Sentinel

**Turn three carriers' incompatible shipment feeds into one ranked list of what an ops team should fix first.**

Shipment Sentinel ingests tracking feeds from multiple carriers (CSV, JSON, pipe-delimited), normalizes them into a single schema, detects delivery exceptions (late, stalled, damaged, lost, customs holds, bad addresses), and scores each one by urgency using business rules the customer can tune. It exposes the result as an HTTP API, a CLI report, and SQL views a BI tool can query directly.

> **Scenario, not a production system.** This project simulates a realistic customer engagement: a mid-market distributor whose ops team spends its mornings reconciling carrier portals by hand. All carriers, customers, and data are fictional and synthetically generated (`python -m sentinel generate`). The mess in the data (duplicates, mixed units and timezones, junk rows) is modeled on problems integrations really hit.

## The customer problem

| What ops does today | What Sentinel does |
|---|---|
| Logs into three carrier portals each morning | Loads all three feeds in one run, idempotently |
| Eyeballs "which ones look bad" | Applies explicit, explainable detection rules |
| Treats a $200 late box like a $20k lost medical shipment | Scores by failure type, days late, declared value, and customer tier |
| Discovers bad data when something breaks | Quarantines every bad row with a reason, and reports it per carrier |

## Quickstart

```bash
make install      # python deps (FastAPI, uvicorn, pytest)
make test         # 26 tests
make demo         # generate feeds -> ingest -> triage -> print the work queue
make serve        # API on http://127.0.0.1:8000  (interactive docs at /docs)
```

Or with Docker: `make docker`. Developed on Python 3.13 (uses `zoneinfo`, so 3.9+).

### What the demo produces

372 raw rows across three feeds, reduced to a ranked queue:

```
Ingested: 357 loaded, 7 superseded, 8 quarantined of 372 rows
Triage: 70 flagged of 152 open shipments (P1=7, P2=28, P3=35)

[P1]  84.8  Lumen Apparel              blueline         BLU857004135
        Dallas, TX -> Richmond, VA   value $2,380
        Open a loss claim with the carrier and start a replacement shipment.
[P1]  81.3  Northgate Medical Supply   coastal_express  CST326372338
        Charlotte, NC -> Sacramento, CA   value $1,839
        Request photos and a damage report from the carrier; arrange a replacement or claim.
```

Each queue item also carries a plain-English summary, e.g.:

> Lumen Apparel: blueline shipment BLU857004135 (Dallas, TX to Richmond, VA). Lost (last scan reads "Unable to locate package at sort facility"); Late (0.7 days past the promised delivery date). Declared value $2,380. Next step: Open a loss claim with the carrier and start a replacement shipment.

## Architecture

```
 carrier files ──► adapters ──► validate ──► SQLite ──► rules ──► scoring ──► work queue
 (CSV/JSON/PSV)   one per       (quarantine   canonical   detect    priority     │
                  carrier       bad rows)     schema      flags     P1/P2/P3     ├─ HTTP API (FastAPI)
                                                                                 ├─ CLI report
                                                                                 └─ SQL views (BI-ready)
```

| Module | Responsibility |
|---|---|
| `sentinel/adapters/` | One class per carrier. Maps that carrier's quirks into the canonical `Shipment`. |
| `sentinel/ingest.py`, `storage.py` | Idempotent loading, newest-scan-wins merging, quarantine, audit log. |
| `sentinel/rules.py` | Exception detection. Every flag carries a human-readable reason. |
| `sentinel/triage.py` | Priority scoring, suggested actions, summaries (template or optional LLM). |
| `sentinel/config.json` | Thresholds, scoring weights, customer tiers, recommended actions. |
| `sentinel/sql/` | Schema plus analytics views (`v_open_exceptions`, `v_carrier_scorecard`, ...). |
| `sentinel/api.py`, `cli.py` | Interfaces. The API is a thin layer over the same functions the CLI uses. |

### API

| Endpoint | Purpose |
|---|---|
| `POST /ingest` | Load all feeds in the data directory, then rebuild the queue |
| `GET /exceptions?priority=P1&carrier=&customer=&limit=` | The ranked work queue |
| `GET /shipments/{carrier}/{tracking_no}` | One shipment with its flags, score, and recommended action |
| `GET /stats` | Carrier scorecard, customer exposure, failure-mode breakdown |
| `GET /rejects` | Quarantined rows and why: the data-quality conversation to have with each carrier |
| `GET /health` | Liveness check (used by the Docker healthcheck) |

## Design decisions

**Adapters per carrier, one canonical schema.** Onboarding a fourth carrier means writing one class (~40 lines) and adding it to a list. Nothing downstream changes. Each adapter's docstring lists the quirks of that feed, which doubles as integration documentation.

**Bad rows are quarantined, never dropped or guessed.** Every row ends up loaded, superseded, or rejected-with-a-reason, and a test asserts the counts reconcile (`read == loaded + superseded + rejected`). One corrupt file doesn't block the other carriers. During development this caught a real bug of mine: all 126 Acme rows were rejected because of a date-parsing mistake, and the reject reasons pointed straight at it.

**Newest scan wins, regardless of file order.** Overlapping feeds deliver stale snapshots after fresh ones. Merging is decided by the carrier's scan timestamp, which makes re-running ingestion safe (tested for idempotency).

**Detection and scoring are deterministic code; a language model is optional and bounded.** The queue order never depends on a model. With `SENTINEL_LLM=1` and an API key, only **P1** items get a model-written two-sentence brief, with the instruction to use only the supplied facts, and any failure falls back to the template. Reasoning: an ops team needs a ranking they can audit and a model's job is wording, not judgment. The client is injected, so this path is unit-tested without network access.

**Business rules live in config, not code.** Tier bonuses, thresholds, and recommended actions are in `config.json`, so the customer's ops lead can tune what "P1" means without a deploy.

**Everything is UTC internally.** Carriers send local time (Acme, Eastern), offsets (Coastal, Pacific), or epochs in seconds *and* milliseconds (BlueLine). All are converted at the boundary.

## Known limitations (and what the customer should decide)

- **Date-only ETAs bias on-time stats.** Acme sends dates without times, which I treat as end of day (the most lenient reading, so we never flag a shipment late a day early). That makes Acme's on-time rate (92.8% in the demo) look better than the others (about 66-68%) for a reason unrelated to performance. A real engagement should confirm Acme's cutoff convention before anyone compares carriers on this number.
- **Scoring weights are reasoned starting points, not tuned.** The right values come from the customer's real cost of each failure type.
- **SQLite and batch ingestion** are a deliberate fit for a single-site pilot. See the deployment playbook for the production path.
- **No authentication on the API.** It's meant to sit behind the customer's network controls or a gateway for a pilot.

## Production path

See [`docs/DEPLOYMENT_PLAYBOOK.md`](docs/DEPLOYMENT_PLAYBOOK.md) for the discovery questions, rollout plan, success metrics, and what would change at scale (Postgres, scheduled/webhook ingestion, auth, observability).

## Project layout

```
sentinel/          application package (adapters, ingest, rules, triage, api, cli, sql/)
tests/             26 tests: adapters, rules/scoring, pipeline invariants, API
docs/              deployment playbook
Dockerfile         non-root, healthchecked, /data volume
Makefile           install / test / demo / serve / docker
```

## Tests

`make test` runs 26 tests covering per-carrier parsing and rejection reasons, rule edge cases (customs holds not double-reported, threshold boundaries), scoring monotonicity (more days late or higher value never lowers priority), merge ordering, idempotent re-ingestion, corrupt-file isolation, SQL views, API validation, and the LLM fallback path.
