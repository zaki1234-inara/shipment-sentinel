# Shipment Sentinel

**Turn three carriers' incompatible shipment feeds into one ranked list of what an ops team should fix first.**

Shipment Sentinel ingests tracking feeds from multiple carriers (CSV, JSON, pipe-delimited), normalizes them into a single schema, detects delivery exceptions (late, stalled, damaged, lost, customs holds, bad addresses), and scores each one by urgency using business rules the customer can tune. It exposes the result as an HTTP API, a CLI report, and SQL views a BI tool can query directly. On top of that sits a **tool-using investigation agent** that works a flagged shipment like an ops analyst would (reads the facts, checks the customer and carrier, writes a case report, drafts a carrier email) with a human approving anything that leaves the system.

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
make test         # 46 tests
make demo         # generate feeds -> ingest -> triage -> print the work queue
make agent-demo   # ...then run the investigation agent on the top exception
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

## Screenshots

**Interactive API docs** (`make serve`, then open `/docs`)

![Shipment Sentinel API docs listing the ingestion, work queue, and agent endpoints](docs/api-docs.png)

**Ranked work queue and an agent investigation** (`make agent-demo`)

![Terminal output showing the top exceptions, a carrier scorecard, and an agent case report with a pending draft](docs/agent-run.png)

*Both screenshots come from the synthetic demo data. The agent shown runs on the offline scripted backend, not a live language model.*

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
| `sentinel/agent/` | Investigation agent: tool registry with guardrails (`tools.py`), bounded loop with audit trail (`loop.py`), model backends (`models.py`), human approval (`drafts.py`). |
| `sentinel/api.py`, `cli.py` | Interfaces. The API is a thin layer over the same functions the CLI uses. |

### API

| Endpoint | Purpose |
|---|---|
| `POST /ingest` | Load all feeds in the data directory, then rebuild the queue |
| `GET /exceptions?priority=P1&carrier=&customer=&limit=` | The ranked work queue |
| `GET /shipments/{carrier}/{tracking_no}` | One shipment with its flags, score, and recommended action |
| `GET /stats` | Carrier scorecard, customer exposure, failure-mode breakdown |
| `GET /rejects` | Quarantined rows and why: the data-quality conversation to have with each carrier |
| `POST /investigate/{carrier}/{tracking_no}` | Run the agent on one flagged shipment; returns the case report and any proposed draft |
| `GET /cases/{id}` | A case with its report and the full tool-call transcript (the audit trail) |
| `GET /drafts?status=` | Emails the agent proposed |
| `POST /drafts/{id}/approve`, `/reject` | The human decision. Only `approve` triggers a send. |
| `GET /health` | Liveness check (used by the Docker healthcheck) |

## Investigation agent

```bash
python -m sentinel investigate                  # top of the queue, or: investigate blueline/BLU857004135
python -m sentinel drafts                       # review what the agent proposed
python -m sentinel approve 1                    # or: reject 1
```

For a flagged shipment the agent runs a bounded tool-use loop (max 8 model turns) over six tools:

| Tool | Kind | Purpose |
|---|---|---|
| `get_shipment`, `get_customer_shipments`, `get_carrier_stats`, `get_customer_sla` | read-only | Gather facts from the same database the queue is built from |
| `draft_carrier_email` | proposes only | Saves one email draft as `pending`. It cannot send. |
| `submit_case_report` | terminal | Structured report: summary, likely cause, evidence, actions, confidence, `needs_human` |

Real output from the demo data (top exception, abridged):

```
Case 1: blueline/BLU857004135  model=scripted-offline  status=complete  steps=6
Lumen Apparel's blueline shipment BLU857004135 (Dallas, TX to Richmond, VA) is P1 (score 84.8) with flag(s): LATE, LOST.
Likely cause: The carrier's last scan says the package cannot be located at a facility.
Confidence: high   Needs human: yes
Draft #1 to exceptions@blueline-logistics.example is PENDING (not sent).
```

**Guardrails are enforced in code, not in the prompt.** The model can ask for anything; the tool layer decides.

- It has **no send tool**. The most it can do is create a `pending` draft, and a person must approve it (`decide()` in `drafts.py`). Sending goes through a single `Mailer` interface; the default only logs, because no email integration is connected.
- **The recipient is never model-controlled.** It comes from `carrier_contacts` in config; a model passing its own `to` argument gets an error back.
- **One draft per case, and only about the shipment under investigation.** Drafting about another shipment is rejected.
- **Carrier-supplied text is treated as untrusted.** Tool results clip it to 300 characters and label it `UNTRUSTED`, and the system prompt says to ignore instructions found in it. A test plants a prompt-injection string in a scan description and asserts the draft recipient is unchanged. This is defense in depth, not a proof against injection: the human approval step is the final backstop.
- **Bounded and failure-tolerant.** Bad tool calls come back to the model as errors; a model or network failure ends the case as `error` instead of crashing; a model that never finishes ends as `max_steps_exceeded`.
- **Auditable.** Every case stores its full transcript (`agent_cases`), and every draft records who decided and when.

**Two backends, one interface.** By default the agent runs on `ScriptedModel`, a deterministic offline stand-in that follows a fixed investigation plan. It is **not a language model**: it exists so the loop, guardrails, audit trail and approval flow can be demoed and tested with no API key. `SENTINEL_AGENT=live` (plus `ANTHROPIC_API_KEY` and `pip install anthropic`) switches to a real model over the Anthropic tool-use API, with the same tools and guardrails. Live mode fails loudly rather than silently falling back.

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
- **No authentication on the API.** It's meant to sit behind the customer's network controls or a gateway for a pilot. This matters more with the agent: anyone who can reach `/drafts/{id}/approve` can approve a send.
- **The live-model path has not been run against the real API.** It is unit-tested against a fake SDK response (message translation, request shape), and the scripted backend exercises everything else, but I have not observed a real model's behavior with these tools. Expect to iterate on the prompt and tool descriptions once it does.
- **No agent evaluation set yet.** The tests check guardrails and plumbing, not the quality of a real model's reports. A real engagement would build a small set of labelled cases and score reports against them before trusting the agent's output.
- **No email integration.** Approving a draft calls a `Mailer` that only logs. Wiring SMTP or a carrier API means implementing one method.

## Production path

See [`docs/DEPLOYMENT_PLAYBOOK.md`](docs/DEPLOYMENT_PLAYBOOK.md) for the discovery questions, rollout plan, success metrics, and what would change at scale (Postgres, scheduled/webhook ingestion, auth, observability).

## Project layout

```
sentinel/          application package (adapters, ingest, rules, triage, api, cli, sql/)
tests/             46 tests: adapters, rules/scoring, pipeline invariants, API, agent guardrails
docs/              deployment playbook
Dockerfile         non-root, healthchecked, /data volume
Makefile           install / test / demo / agent-demo / serve / docker
```

## Tests

`make test` runs 46 tests covering per-carrier parsing and rejection reasons, rule edge cases (customs holds not double-reported, threshold boundaries), scoring monotonicity (more days late or higher value never lowers priority), merge ordering, idempotent re-ingestion, corrupt-file isolation, SQL views, API validation, and the LLM fallback path.

The agent tests include a deliberately misbehaving model that tries to draft about another shipment, choose its own recipient, call a nonexistent send tool, write two drafts, and submit an invalid report; the test asserts each attempt is refused and exactly one draft, addressed to the configured contact, exists. Others cover the bounded loop, model failure, prompt-injection text in carrier data, and the approval flow (nothing sent until approved, a failed send leaves the draft pending, a rejected draft can't be revived).
