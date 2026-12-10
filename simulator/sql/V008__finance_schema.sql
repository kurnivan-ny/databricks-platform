-- Finance (owner: finance): store and DC operating expenses and the sales budget.
--
-- store_expenses keeps STAFF until phase 7 (staff cost = worked hours x hourly_rate plus
-- overtime from hr.shifts); the contract's end state drops it in favour of hr.
-- The current month accrues (month to date) and is updated; older months are final.
CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE finance.store_expenses (
  store_id      text          NOT NULL REFERENCES mdm.stores (store_id),
  expense_month date          NOT NULL CHECK (expense_month = date_trunc('month', expense_month)::date),
  category      text          NOT NULL CHECK (category IN ('RENT', 'STAFF', 'UTILITIES', 'MARKETING')),
  amount        numeric(12,2) NOT NULL,
  created_at    timestamptz   NOT NULL DEFAULT now(),
  updated_at    timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, expense_month, category)
);

CREATE TABLE finance.dc_expenses (
  dc_id         text          NOT NULL REFERENCES mdm.distribution_centers (dc_id),
  expense_month date          NOT NULL CHECK (expense_month = date_trunc('month', expense_month)::date),
  category      text          NOT NULL CHECK (category IN ('RENT', 'UTILITIES')),
  amount        numeric(12,2) NOT NULL,
  created_at    timestamptz   NOT NULL DEFAULT now(),
  updated_at    timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (dc_id, expense_month, category)
);

CREATE TABLE finance.sales_budget (
  store_id         text          NOT NULL REFERENCES mdm.stores (store_id),
  budget_month     date          NOT NULL CHECK (budget_month = date_trunc('month', budget_month)::date),
  budget_net_sales numeric(14,2) NOT NULL,
  created_at       timestamptz   NOT NULL DEFAULT now(),
  updated_at       timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, budget_month)
);

CREATE INDEX store_expenses_updated_at ON finance.store_expenses (updated_at);
CREATE INDEX dc_expenses_updated_at ON finance.dc_expenses (updated_at);
CREATE INDEX sales_budget_updated_at ON finance.sales_budget (updated_at);

SELECT pos.add_touch_triggers('finance');
