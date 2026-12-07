"""Back-office data derived from the POS sales: store inventory and finance.

The simulator runs :data:`STATEMENTS` after every ``seed`` and ``tick``, in one transaction
(``PostgresPos.sync_back_office``). Every statement is idempotent and only touches rows
that are new or changed, so re-running is safe and cheap; the results are deterministic
given the POS data.

Inventory (schema ``inventory``)
  * OPENING stock per store and product: 1.5 x its average weekly units over the first 28
    trading days (at least 6), on the first day the pair has sales.
  * SALE / RETURN movement per POS line: sales take stock out, returns put it back.
  * Weekly supplier RECEIPT every Monday: last week's net units sold, rounded to cases of
    6. Stock therefore swings around the opening level and can run out (or go negative)
    in a peak week, which the inventory project reports.
  * ``stock_on_hand`` = the sum of movements, updated only when it changes.

Finance (schema ``finance``)
  * ``store_expenses`` per store and month: RENT 25 per m2, UTILITIES 4 per m2 (x1.2 in
    winter, x1.1 in summer), STAFF 4,500 + 0.35 per visitor, MARKETING 2 % of net sales.
    Months from the store's first trading month; the current and previous month are
    recomputed (the current month accrues), older months are only filled when missing.
  * ``sales_budget`` per store and month of the current year: last year's net sales of
    that month x 1.05. Inserted once, never changed; months without last-year sales get none.

Net sales follow the KPI definition: sales lines (quantity x price - discount) minus the
refunded amount of return lines.
"""

from __future__ import annotations

CASE_SIZE = 6

OPENING = """
INSERT INTO inventory.stock_movements
  (store_id, product_id, movement_type, quantity, business_date, source_ref)
WITH lines AS (
  SELECT t.store_id, l.product_id, t.business_date, l.quantity
  FROM pos.transaction_lines AS l
  JOIN pos.transactions AS t USING (txn_id)
  WHERE t.txn_type = 'SALE' AND t.store_id IS NOT NULL
),
first_day AS (
  SELECT store_id, product_id, min(business_date) AS first_date
  FROM lines GROUP BY store_id, product_id
),
first_weeks AS (
  SELECT f.store_id, f.product_id, f.first_date, sum(l.quantity) AS units
  FROM first_day AS f
  JOIN lines AS l
    ON l.store_id = f.store_id AND l.product_id = f.product_id
   AND l.business_date < f.first_date + 28
  GROUP BY f.store_id, f.product_id, f.first_date
)
SELECT store_id, product_id, 'OPENING',
       greatest(6, ceil(1.5 * units / 4.0))::integer,
       first_date, store_id || ':' || product_id
FROM first_weeks
ON CONFLICT (movement_type, source_ref) DO NOTHING
"""

SALES = """
INSERT INTO inventory.stock_movements
  (store_id, product_id, movement_type, quantity, business_date, source_ref)
SELECT t.store_id, l.product_id, t.txn_type,
       CASE WHEN t.txn_type = 'SALE' THEN -l.quantity ELSE l.quantity END,
       t.business_date, l.txn_id || ':' || l.line_no
FROM pos.transaction_lines AS l
JOIN pos.transactions AS t USING (txn_id)
WHERE t.store_id IS NOT NULL
  -- only recent days: the POS rewrites at most the last day (it re-runs it during trading)
  AND t.business_date >= coalesce(
        (SELECT max(business_date) FROM inventory.stock_movements
         WHERE movement_type IN ('SALE', 'RETURN')) - 1,
        DATE '1900-01-01')
ON CONFLICT (movement_type, source_ref) DO NOTHING
"""

RECEIPTS = """
INSERT INTO inventory.stock_movements
  (store_id, product_id, movement_type, quantity, business_date, source_ref)
WITH weekly AS (
  SELECT store_id, product_id,
         date_trunc('week', business_date)::date + 7 AS delivery_date,
         -sum(quantity) AS net_units
  FROM inventory.stock_movements
  WHERE movement_type IN ('SALE', 'RETURN')
    AND business_date >= coalesce(
          (SELECT max(business_date) FROM inventory.stock_movements
           WHERE movement_type = 'RECEIPT') - 7,
          DATE '1900-01-01')
  GROUP BY store_id, product_id, date_trunc('week', business_date)
)
SELECT store_id, product_id, 'RECEIPT',
       (round(net_units / %(case_size)s::numeric) * %(case_size)s)::integer,
       delivery_date, store_id || ':' || product_id || ':' || delivery_date
FROM weekly
WHERE delivery_date <= %(today)s  -- the week is over: deliver on its following Monday
  AND round(net_units / %(case_size)s::numeric) > 0
ON CONFLICT (movement_type, source_ref) DO NOTHING
"""

ON_HAND = """
INSERT INTO inventory.stock_on_hand AS s (store_id, product_id, quantity, last_movement_date)
SELECT store_id, product_id, sum(quantity), max(business_date)
FROM inventory.stock_movements
GROUP BY store_id, product_id
ON CONFLICT (store_id, product_id) DO UPDATE
  SET quantity = EXCLUDED.quantity, last_movement_date = EXCLUDED.last_movement_date
  WHERE s.quantity <> EXCLUDED.quantity OR s.last_movement_date <> EXCLUDED.last_movement_date
"""

EXPENSES = """
WITH months AS (
  SELECT s.store_id, s.selling_area_m2, m::date AS expense_month
  FROM pos.stores AS s
  CROSS JOIN LATERAL generate_series(
    (SELECT date_trunc('month', min(business_date)) FROM pos.transactions t
     WHERE t.store_id = s.store_id),
    date_trunc('month', %(today)s::date),
    INTERVAL '1 month') AS m
),
todo AS (
  -- the current and previous month (still changing), plus any month not filled yet
  SELECT * FROM months AS m
  WHERE m.expense_month >= date_trunc('month', %(today)s::date) - INTERVAL '1 month'
     OR NOT EXISTS (SELECT 1 FROM finance.store_expenses e
                    WHERE e.store_id = m.store_id AND e.expense_month = m.expense_month)
),
sales AS (
  SELECT t.store_id, date_trunc('month', t.business_date)::date AS expense_month,
         sum(CASE WHEN t.txn_type = 'SALE'
                  THEN l.quantity * l.unit_price - l.discount_amount
                  ELSE -(l.quantity * l.unit_price - l.discount_amount) END) AS net_sales
  FROM pos.transaction_lines AS l
  JOIN pos.transactions AS t USING (txn_id)
  WHERE t.business_date >= (SELECT min(expense_month) FROM todo)
  GROUP BY t.store_id, date_trunc('month', t.business_date)
),
visits AS (
  SELECT store_id, date_trunc('month', business_date)::date AS expense_month,
         sum(visitors) AS visitors
  FROM pos.store_traffic
  WHERE business_date >= (SELECT min(expense_month) FROM todo)
  GROUP BY store_id, date_trunc('month', business_date)
),
amounts AS (
  SELECT d.store_id, d.expense_month, c.category,
         round(CASE c.category
           WHEN 'RENT' THEN d.selling_area_m2 * 25.0
           WHEN 'UTILITIES' THEN d.selling_area_m2 * 4.0 * CASE
             WHEN extract(month FROM d.expense_month) IN (12, 1, 2) THEN 1.2
             WHEN extract(month FROM d.expense_month) IN (6, 7, 8) THEN 1.1
             ELSE 1.0 END
           WHEN 'STAFF' THEN 4500 + 0.35 * coalesce(v.visitors, 0)
           WHEN 'MARKETING' THEN 0.02 * greatest(coalesce(s.net_sales, 0), 0)
         END, 2) AS amount
  FROM todo AS d
  CROSS JOIN (VALUES ('RENT'), ('STAFF'), ('UTILITIES'), ('MARKETING')) AS c (category)
  LEFT JOIN sales AS s ON s.store_id = d.store_id AND s.expense_month = d.expense_month
  LEFT JOIN visits AS v ON v.store_id = d.store_id AND v.expense_month = d.expense_month
)
INSERT INTO finance.store_expenses AS e (store_id, expense_month, category, amount)
SELECT store_id, expense_month, category, amount FROM amounts
ON CONFLICT (store_id, expense_month, category) DO UPDATE
  SET amount = EXCLUDED.amount
  WHERE e.amount <> EXCLUDED.amount
"""

BUDGET = """
WITH months AS (
  SELECT m::date AS budget_month
  FROM generate_series(date_trunc('year', %(today)s::date),
                       date_trunc('year', %(today)s::date) + INTERVAL '11 months',
                       INTERVAL '1 month') AS m
),
last_year AS (
  SELECT t.store_id,
         (date_trunc('month', t.business_date) + INTERVAL '1 year')::date AS budget_month,
         sum(CASE WHEN t.txn_type = 'SALE'
                  THEN l.quantity * l.unit_price - l.discount_amount
                  ELSE -(l.quantity * l.unit_price - l.discount_amount) END) AS net_sales
  FROM pos.transaction_lines AS l
  JOIN pos.transactions AS t USING (txn_id)
  WHERE t.store_id IS NOT NULL
    AND t.business_date >= date_trunc('year', %(today)s::date) - INTERVAL '1 year'
    AND t.business_date < date_trunc('year', %(today)s::date)
  GROUP BY t.store_id, date_trunc('month', t.business_date)
)
INSERT INTO finance.sales_budget (store_id, budget_month, budget_net_sales)
SELECT y.store_id, y.budget_month, round(y.net_sales * 1.05, 2)
FROM last_year AS y
JOIN months USING (budget_month)
WHERE y.net_sales > 0
ON CONFLICT (store_id, budget_month) DO NOTHING
"""

# Order matters: movements before receipts (receipts replace last week's sales) and before
# on-hand; expenses and budget only read POS tables.
STATEMENTS: tuple[tuple[str, str], ...] = (
    ("inventory opening stock", OPENING),
    ("inventory sale/return movements", SALES),
    ("inventory weekly receipts", RECEIPTS),
    ("inventory stock on hand", ON_HAND),
    ("finance store expenses", EXPENSES),
    ("finance sales budget", BUDGET),
)
