-- Customer service tickets per store, month opened, channel and reason.
--   resolved      tickets with a resolved_at; resolution_hours sums their hours
--   sla_met       resolved within 48 hours (one number in this file). Kept at 48 h on 2026-12-22: 99.1 % of
--                 4,949 resolved tickets met it (median 12.8 h, p95 33.5 h), so the data does not argue for a
--                 different standard; 24 h would be met by 82 %. The business confirms the SLA.
--   rated         resolved tickets with a CSAT rating; satisfied = rating 4 or 5
--   open_tickets  not resolved yet (a ticket resolves some hours or days after opening)
-- Tickets with no store (phone, online) book to the virtual store S900, as online sales do.
-- *_py: same store, channel and reason, tickets opened on the same calendar days one year
-- earlier (like-for-like for the running month); NULL = less than a year of data.
WITH tickets AS (
  SELECT
    t.ticket_id,
    t.store_id,
    t.channel,
    t.reason,
    CAST(DATE_TRUNC('MONTH', t.opened_date) AS DATE) AS month,
    t.opened_date,
    t.resolved_at IS NOT NULL AS is_resolved,
    t.resolution_hours,
    t.csat,
    t.resolved_at IS NOT NULL AND t.resolution_hours <= 48 AS in_sla
  FROM ${catalog}.${silver_schema}.crm_service_tickets AS t
),
bounds AS (
  SELECT
    CAST(DATE_TRUNC('MONTH', MIN(opened_date)) AS DATE) AS first_month,
    MAX(opened_date) AS last_date
  FROM tickets
),
monthly AS (
  SELECT
    store_id,
    month,
    channel,
    reason,
    COUNT(*) AS tickets,
    SUM(CASE WHEN is_resolved THEN 1 ELSE 0 END) AS resolved_tickets,
    SUM(CASE WHEN is_resolved THEN resolution_hours ELSE 0 END) AS resolution_hours,
    SUM(CASE WHEN in_sla THEN 1 ELSE 0 END) AS sla_met_tickets,
    SUM(CASE WHEN csat IS NOT NULL THEN 1 ELSE 0 END) AS rated_tickets,
    SUM(CASE WHEN csat >= 4 THEN 1 ELSE 0 END) AS satisfied_tickets,
    SUM(CASE WHEN is_resolved THEN 0 ELSE 1 END) AS open_tickets
  FROM tickets
  GROUP BY store_id, month, channel, reason
),
ly AS (
  SELECT
    m.store_id,
    m.month,
    m.channel,
    m.reason,
    COUNT(t.ticket_id) AS tickets_py,
    SUM(CASE WHEN t.is_resolved THEN 1 ELSE 0 END) AS resolved_tickets_py,
    SUM(CASE WHEN t.is_resolved THEN t.resolution_hours ELSE 0 END) AS resolution_hours_py,
    SUM(CASE WHEN t.in_sla THEN 1 ELSE 0 END) AS sla_met_tickets_py,
    SUM(CASE WHEN t.csat IS NOT NULL THEN 1 ELSE 0 END) AS rated_tickets_py,
    SUM(CASE WHEN t.csat >= 4 THEN 1 ELSE 0 END) AS satisfied_tickets_py
  FROM monthly AS m
  CROSS JOIN bounds AS b
  LEFT JOIN tickets AS t
    ON t.store_id = m.store_id
   AND t.channel = m.channel
   AND t.reason = m.reason
   AND t.opened_date BETWEEN ADD_MONTHS(m.month, -12)
                         AND ADD_MONTHS(LEAST(LAST_DAY(m.month), b.last_date), -12)
  GROUP BY m.store_id, m.month, m.channel, m.reason
)
SELECT
  m.store_id,
  m.month,
  m.channel,
  m.reason,
  s.region,
  m.tickets,
  m.resolved_tickets,
  m.resolution_hours,
  m.sla_met_tickets,
  m.rated_tickets,
  m.satisfied_tickets,
  m.open_tickets,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.tickets_py END AS tickets_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.resolved_tickets_py END AS resolved_tickets_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.resolution_hours_py END AS resolution_hours_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.sla_met_tickets_py END AS sla_met_tickets_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.rated_tickets_py END AS rated_tickets_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.satisfied_tickets_py END AS satisfied_tickets_py,
  m.month = MAX(m.month) OVER () AS is_current_month
FROM monthly AS m
CROSS JOIN bounds AS b
LEFT JOIN ly AS l
  ON l.store_id = m.store_id AND l.month = m.month AND l.channel = m.channel AND l.reason = m.reason
LEFT JOIN ${catalog}.${gold_schema}.dim_store AS s
  ON s.store_id = m.store_id AND s.is_current
