-- NPS survey answers per selling store, month and channel (STORE or ONLINE).
--   promoters   score 9-10      passives   score 7-8      detractors   score 0-6
--   NPS = (promoters - detractors) / responses, shown in points (-100 to +100) by the metric view.
--   identified  answers given by a member (customer_id present); the rest are anonymous.
-- Online orders not fulfilled by a store book to the virtual store S900, as online sales do.
-- *_py: same store and channel, answers on the same calendar days one year earlier
-- (like-for-like for the running month); NULL = less than a year of data.
WITH answers AS (
  SELECT
    store_id,
    channel,
    response_date,
    CAST(DATE_TRUNC('MONTH', response_date) AS DATE) AS month,
    CASE WHEN score >= 9 THEN 1 ELSE 0 END AS is_promoter,
    CASE WHEN score BETWEEN 7 AND 8 THEN 1 ELSE 0 END AS is_passive,
    CASE WHEN score <= 6 THEN 1 ELSE 0 END AS is_detractor,
    CASE WHEN customer_id IS NOT NULL THEN 1 ELSE 0 END AS is_identified
  FROM ${catalog}.${silver_schema}.crm_nps_responses
),
bounds AS (
  SELECT
    CAST(DATE_TRUNC('MONTH', MIN(response_date)) AS DATE) AS first_month,
    MAX(response_date) AS last_date
  FROM answers
),
monthly AS (
  SELECT
    store_id,
    month,
    channel,
    COUNT(*) AS responses,
    SUM(is_promoter) AS promoters,
    SUM(is_passive) AS passives,
    SUM(is_detractor) AS detractors,
    SUM(is_identified) AS identified_responses
  FROM answers
  GROUP BY store_id, month, channel
),
ly AS (
  SELECT
    m.store_id,
    m.month,
    m.channel,
    COUNT(a.store_id) AS responses_py,
    COALESCE(SUM(a.is_promoter), 0) AS promoters_py,
    COALESCE(SUM(a.is_detractor), 0) AS detractors_py
  FROM monthly AS m
  CROSS JOIN bounds AS b
  LEFT JOIN answers AS a
    ON a.store_id = m.store_id
   AND a.channel = m.channel
   AND a.response_date BETWEEN ADD_MONTHS(m.month, -12)
                           AND ADD_MONTHS(LEAST(LAST_DAY(m.month), b.last_date), -12)
  GROUP BY m.store_id, m.month, m.channel
)
SELECT
  m.store_id,
  m.month,
  m.channel,
  s.region,
  m.responses,
  m.promoters,
  m.passives,
  m.detractors,
  m.identified_responses,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.responses_py END AS responses_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.promoters_py END AS promoters_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.detractors_py END AS detractors_py,
  m.month = MAX(m.month) OVER () AS is_current_month
FROM monthly AS m
CROSS JOIN bounds AS b
LEFT JOIN ly AS l
  ON l.store_id = m.store_id AND l.month = m.month AND l.channel = m.channel
LEFT JOIN ${catalog}.${gold_schema}.dim_store AS s
  ON s.store_id = m.store_id AND s.is_current
