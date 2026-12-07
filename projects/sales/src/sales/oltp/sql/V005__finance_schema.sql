-- Back office: store operating expenses and sales budgets, kept by the simulator
-- (sales.oltp.backoffice). Read by the finance project (lakehouse_ro, read-only).
--
--   store_expenses  one row per store, month and category (RENT, STAFF, UTILITIES,
--                   MARKETING). The current month accrues and is updated during the month.
--   sales_budget    net-sales budget per store and month (last year's actual +5 %), set
--                   once and never changed.
CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE finance.store_expenses (
  store_id      text          NOT NULL REFERENCES pos.stores (store_id),
  expense_month date          NOT NULL CHECK (expense_month = date_trunc('month', expense_month)::date),
  category      text          NOT NULL CHECK (category IN ('RENT', 'STAFF', 'UTILITIES', 'MARKETING')),
  amount        numeric(12,2) NOT NULL,
  created_at    timestamptz   NOT NULL DEFAULT now(),
  updated_at    timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, expense_month, category)
);

CREATE TABLE finance.sales_budget (
  store_id         text          NOT NULL REFERENCES pos.stores (store_id),
  budget_month     date          NOT NULL CHECK (budget_month = date_trunc('month', budget_month)::date),
  budget_net_sales numeric(14,2) NOT NULL,
  created_at       timestamptz   NOT NULL DEFAULT now(),
  updated_at       timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, budget_month)
);

CREATE TRIGGER store_expenses_touch BEFORE UPDATE ON finance.store_expenses
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER sales_budget_touch BEFORE UPDATE ON finance.sales_budget
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();

CREATE INDEX store_expenses_updated_at ON finance.store_expenses (updated_at);
CREATE INDEX sales_budget_updated_at ON finance.sales_budget (updated_at);

GRANT USAGE ON SCHEMA finance TO lakehouse_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA finance TO lakehouse_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA finance GRANT SELECT ON TABLES TO lakehouse_ro;
