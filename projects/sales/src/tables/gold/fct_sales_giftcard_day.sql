-- Gift card and store credit ledger facts per issuing store and day (phase 13.2). A gift card or store
-- credit SALE is not merchandise sales: it is never a pos.transactions row, so it is never in net sales
-- (a liability until redeemed). A redemption is the payment method GIFT_CARD of a store receipt (see
-- fct_sales_payment_day). Breakage = value of cards that expired unredeemed.
--   Every ledger entry belongs to the store that issued the card, so the balance of a store is the
--   liability it carries; the spine has one row per issuing store and day from the first entry to the
--   latest data day, so closing_balance has a value every day.
--   gift_card_sales      : value of ISSUE entries of GIFT_CARD cards (sold to a customer)
--   store_credit_issued  : value of ISSUE entries of STORE_CREDIT cards (a refund kept as credit)
--   issued_value         : both; redeemed_value / expired_value are positive numbers (ledger sign flipped)
--   adjustments          : signed ADJUST entries
--   closing_balance      : running sum of the ledger = issued - redeemed - expired + adjustments
--   is_latest / is_month_end : the snapshot rows to read the outstanding balance from (never sum a balance over days)
--   *_py : same store and calendar day one year earlier; NULL when the store had no ledger yet that day.
WITH entries AS (
  SELECT
    c.issuing_store_id AS store_id,
    e.entry_date AS business_date,
    SUM(CASE WHEN e.entry_type = 'ISSUE' AND c.card_type = 'GIFT_CARD' THEN e.amount ELSE 0 END) AS gift_card_sales,
    SUM(CASE WHEN e.entry_type = 'ISSUE' AND c.card_type = 'GIFT_CARD' THEN 1 ELSE 0 END) AS gift_cards_sold,
    SUM(CASE WHEN e.entry_type = 'ISSUE' AND c.card_type = 'STORE_CREDIT' THEN e.amount ELSE 0 END) AS store_credit_issued,
    SUM(CASE WHEN e.entry_type = 'ISSUE' AND c.card_type = 'STORE_CREDIT' THEN 1 ELSE 0 END) AS store_credits_issued,
    SUM(CASE WHEN e.entry_type = 'REDEEM' THEN -e.amount ELSE 0 END) AS redeemed_value,
    SUM(CASE WHEN e.entry_type = 'REDEEM' THEN 1 ELSE 0 END) AS redemptions,
    SUM(CASE WHEN e.entry_type = 'EXPIRE' THEN -e.amount ELSE 0 END) AS expired_value,
    SUM(CASE WHEN e.entry_type = 'EXPIRE' THEN 1 ELSE 0 END) AS expired_cards,
    SUM(CASE WHEN e.entry_type = 'ADJUST' THEN e.amount ELSE 0 END) AS adjustments
  FROM ${catalog}.${silver_schema}.sales_gift_card_ledger AS e
  JOIN ${catalog}.${silver_schema}.sales_gift_cards AS c ON c.card_id = e.card_id
  GROUP BY c.issuing_store_id, e.entry_date
),
bounds AS (
  SELECT
    MIN(business_date) AS first_date,
    GREATEST(MAX(business_date), (SELECT MAX(business_date)
      FROM ${catalog}.${silver_schema}.sales_transaction_lines)) AS last_date
  FROM entries
),
days AS (
  SELECT EXPLODE(SEQUENCE(first_date, last_date, INTERVAL 1 DAY)) AS business_date FROM bounds
),
spine AS (
  SELECT st.store_id, d.business_date
  FROM (SELECT DISTINCT store_id FROM entries) AS st
  CROSS JOIN days AS d
),
cy AS (
  SELECT
    sp.store_id,
    sp.business_date,
    COALESCE(e.gift_card_sales, 0) AS gift_card_sales,
    COALESCE(e.gift_cards_sold, 0) AS gift_cards_sold,
    COALESCE(e.store_credit_issued, 0) AS store_credit_issued,
    COALESCE(e.store_credits_issued, 0) AS store_credits_issued,
    COALESCE(e.redeemed_value, 0) AS redeemed_value,
    COALESCE(e.redemptions, 0) AS redemptions,
    COALESCE(e.expired_value, 0) AS expired_value,
    COALESCE(e.expired_cards, 0) AS expired_cards,
    COALESCE(e.adjustments, 0) AS adjustments,
    SUM(COALESCE(e.gift_card_sales, 0) + COALESCE(e.store_credit_issued, 0) - COALESCE(e.redeemed_value, 0)
        - COALESCE(e.expired_value, 0) + COALESCE(e.adjustments, 0))
      OVER (PARTITION BY sp.store_id ORDER BY sp.business_date) AS closing_balance
  FROM spine AS sp
  LEFT JOIN entries AS e ON e.store_id = sp.store_id AND e.business_date = sp.business_date
)
SELECT
  c.store_id,
  c.business_date,
  CAST(DATE_TRUNC('MONTH', c.business_date) AS DATE) AS month,
  s.region,
  c.gift_card_sales,
  c.gift_cards_sold,
  c.store_credit_issued,
  c.store_credits_issued,
  c.gift_card_sales + c.store_credit_issued AS issued_value,
  c.redeemed_value,
  c.redemptions,
  c.expired_value,
  c.expired_cards,
  c.adjustments,
  c.closing_balance,
  c.business_date = b.last_date AS is_latest,
  c.business_date = LAST_DAY(c.business_date) AS is_month_end,
  p.gift_card_sales AS gift_card_sales_py,
  p.store_credit_issued AS store_credit_issued_py,
  p.gift_card_sales + p.store_credit_issued AS issued_value_py,
  p.redeemed_value AS redeemed_value_py,
  p.expired_value AS expired_value_py,
  p.closing_balance AS closing_balance_py
FROM cy AS c
CROSS JOIN bounds AS b
JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = c.store_id AND s.is_current
LEFT JOIN cy AS p ON p.store_id = c.store_id AND p.business_date = ADD_MONTHS(c.business_date, -12)
