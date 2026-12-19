# Deployment Playbook: Shipment Sentinel

How I would take this from a working prototype to a live pilot at a customer site. Written the way I'd hand it to the customer's ops lead and IT contact.

## 1. Discovery: questions to answer before changing anything

**Operations**
- Who looks at exceptions today, how often, and what do they do first? (This defines the queue's real consumer.)
- What does a missed exception cost, by type? A lost pallet, a damaged high-value item, and a day-late grocery order are not equivalent. These answers become the scoring weights.
- Which customers have contractual SLAs? These become the tier list in `config.json`.

**Data**
- How does each carrier deliver data today: portal export, SFTP, email attachment, API, webhook? (Determines whether ingestion is batch or event-driven.)
- For every date field: what timezone, and what does a date-only value mean? (Acme's date-only ETA is the example in this repo: the answer changes on-time rates.)
- Can we get a sample of real feeds, including known-bad ones? Synthetic data proves the design; real data finds the surprises.

**Constraints**
- Where may this run (their cloud account, on-prem, ours)? What data classification applies to customer names and shipment values?
- Who owns the system after the pilot, and who gets paged when ingestion fails?

## 2. Pilot rollout

| Week | Goal | Exit criterion |
|---|---|---|
| 1 | Ingest one carrier's real feed read-only; review the reject report with the customer | Reject rate understood and explained; each reject reason is either fixed in the adapter or reported to the carrier |
| 2 | All carriers in; run Sentinel's queue **alongside** the existing manual process | Ops lead can say, for a sample day, which exceptions each method caught that the other missed |
| 3 | Tune scoring weights and tiers against the ops lead's own ranking of last week's incidents | Sentinel's top 10 matches the ops lead's top 10 closely enough that they trust the order |
| 4 | Make it the primary morning workflow; keep the manual check as a fallback for one more week | Manual process retired or reduced to spot checks |

The comparison in week 2 is the point of the pilot: it produces evidence, not a demo.

## 3. Success metrics (agree these in week 1)

- **Time to triage:** minutes from morning start to a decided action list. Baseline it first.
- **Exceptions caught before the customer calls:** share of flagged issues the ops team acted on before a complaint.
- **Queue precision:** share of P1 items the ops lead agrees were P1. Below about 80% means the weights need work.
- **Data quality:** reject rate per carrier, trending down as carriers fix their feeds.

## 4. Operating it

- **Scheduling:** run `python -m sentinel run` from cron or the customer's scheduler after each carrier's file lands. It is idempotent, so a double run or a retry is harmless.
- **Failure signals:** a nonzero reject count, a carrier file that did not arrive, or `ingest_runs` showing zero rows read for a carrier are the three things to alert on. The `ingest_runs` table is the audit log.
- **Tuning:** thresholds, tiers, and recommended actions are in `sentinel/config.json`. The ops lead can change them without a code deploy; tests guard the scoring invariants.
- **Runbook, first question for any complaint:** "Show me the shipment" -> `GET /shipments/{carrier}/{tracking}` returns the raw facts, each flag with its reason, the score, and the action. Every decision is explainable from that response.

## 5. What changes at scale

| Today (pilot) | At scale | Why |
|---|---|---|
| SQLite file | Postgres | Concurrent writers, backups, managed hosting. SQL views port with minimal changes. |
| Batch files on a schedule | SFTP pickup, carrier webhooks or APIs into a queue | Lower latency; at-least-once delivery is already safe because ingestion is idempotent. |
| Triage rebuilt from scratch each run | Incremental triage on changed shipments | Full rebuild is fine at thousands of rows, wasteful at millions. |
| No auth | OIDC/SSO at a gateway, role-based access to customer data | Shipment values and customer names are commercially sensitive. |
| Logs to stdout | Structured logs, metrics (rows read/rejected per carrier, queue depth), alerting | So failures are noticed by monitoring, not by the ops lead. |
| Config in a JSON file | Config in the database with an audit trail and an edit UI | So tuning leaves a record of who changed what and when. |

## 6. Risks I would raise up front

- **A carrier changes its file format without notice.** Mitigation: the adapter rejects rows it can't parse (rather than guessing), and a sudden jump in reject rate is an alert.
- **Scores look authoritative but are only as good as the weights.** Mitigation: week-3 calibration against the ops lead's judgment, and every score is decomposable into its reasons.
- **Overreliance on the model-written summaries.** Mitigation: the model never influences detection or ranking, is limited to P1 wording, and falls back to a template.
- **The investigation agent says something wrong, or acts on injected text.** Mitigation: it has no send capability, every outbound email needs a human click, its recipient is fixed by config, and every case keeps a full transcript. Before enabling the live model, build a small labelled set of past incidents and score the agent's reports against the ops lead's judgment; start with the agent in suggest-only mode and track how often the human edits or rejects its drafts. That rate is the trust metric for deciding whether it ever earns more autonomy.
