-- Analytics views. These are what an ops lead (or a BI tool) queries directly.

-- Work queue: everything flagged, most urgent first.
CREATE VIEW IF NOT EXISTS v_open_exceptions AS
SELECT t.priority,
       t.priority_score,
       s.customer,
       s.carrier,
       s.tracking_no,
       s.origin,
       s.destination,
       s.status,
       s.declared_value_usd,
       t.suggested_action,
       t.summary
FROM triage t
JOIN shipments s ON s.carrier = t.carrier AND s.tracking_no = t.tracking_no
ORDER BY t.priority_score DESC;

-- Carrier performance: on-time rate on delivered freight, and share of volume in exception.
CREATE VIEW IF NOT EXISTS v_carrier_scorecard AS
SELECT s.carrier,
       COUNT(*)                                                         AS shipments,
       SUM(s.status = 'delivered')                                      AS delivered,
       ROUND(100.0 * SUM(s.status = 'delivered' AND s.last_event_at <= s.promised_at)
                   / NULLIF(SUM(s.status = 'delivered'), 0), 1)         AS on_time_pct,
       COUNT(t.tracking_no)                                             AS flagged,
       ROUND(100.0 * COUNT(t.tracking_no) / COUNT(*), 1)                AS flagged_pct
FROM shipments s
LEFT JOIN triage t ON t.carrier = s.carrier AND t.tracking_no = s.tracking_no
GROUP BY s.carrier;

-- Customer exposure: where the money at risk sits.
CREATE VIEW IF NOT EXISTS v_customer_exposure AS
SELECT s.customer,
       COUNT(*)                                       AS flagged_shipments,
       SUM(t.priority = 'P1')                         AS p1_count,
       ROUND(SUM(COALESCE(s.declared_value_usd, 0)), 2) AS value_at_risk_usd
FROM triage t
JOIN shipments s ON s.carrier = t.carrier AND s.tracking_no = t.tracking_no
GROUP BY s.customer
ORDER BY value_at_risk_usd DESC;

-- Which failure modes each carrier produces.
CREATE VIEW IF NOT EXISTS v_flag_breakdown AS
SELECT s.carrier, f.code, COUNT(*) AS n
FROM exception_flags f
JOIN shipments s ON s.carrier = f.carrier AND s.tracking_no = f.tracking_no
GROUP BY s.carrier, f.code
ORDER BY s.carrier, n DESC;
