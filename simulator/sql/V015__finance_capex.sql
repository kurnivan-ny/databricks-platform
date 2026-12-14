-- Phase 12.1 (finance): operating expense budget, store capex and monthly depreciation.
--
--   finance.opex_budget    per store, month and expense category (the categories of
--                          finance.store_expenses); insert-only.
--   finance.store_capex    opening fit-outs and refurbishments (insert-only).
--   finance.depreciation   straight-line monthly charge per capex item (insert-only).
CREATE TABLE finance.opex_budget (
  store_id      text          NOT NULL REFERENCES mdm.stores (store_id),
  budget_month  date          NOT NULL CHECK (budget_month = date_trunc('month', budget_month)::date),
  category      text          NOT NULL CHECK (category IN ('RENT', 'STAFF', 'UTILITIES', 'MARKETING')),
  budget_amount numeric(12,2) NOT NULL CHECK (budget_amount >= 0),
  created_at    timestamptz   NOT NULL DEFAULT now(),
  updated_at    timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, budget_month, category)
);

CREATE TABLE finance.store_capex (
  capex_id           text          PRIMARY KEY,
  store_id           text          NOT NULL REFERENCES mdm.stores (store_id),
  capex_date         date          NOT NULL,
  capex_type         text          NOT NULL CHECK (capex_type IN ('OPENING_FITOUT', 'REFURBISHMENT')),
  asset_type         text          NOT NULL CHECK (asset_type IN
    ('LEASEHOLD_IMPROVEMENT', 'FIXTURES', 'EQUIPMENT', 'IT_POS')),
  amount             numeric(14,2) NOT NULL CHECK (amount > 0),
  useful_life_months integer       NOT NULL CHECK (useful_life_months > 0),
  created_at         timestamptz   NOT NULL DEFAULT now(),
  updated_at         timestamptz   NOT NULL DEFAULT now()
);

-- The charge starts the month after the capex date and ends when the life is used up;
-- net_book_value is what is left after this month's charge.
CREATE TABLE finance.depreciation (
  capex_id           text          NOT NULL REFERENCES finance.store_capex (capex_id),
  depreciation_month date          NOT NULL CHECK (depreciation_month = date_trunc('month', depreciation_month)::date),
  store_id           text          NOT NULL REFERENCES mdm.stores (store_id),
  amount             numeric(12,2) NOT NULL CHECK (amount > 0),
  net_book_value     numeric(14,2) NOT NULL CHECK (net_book_value >= 0),
  created_at         timestamptz   NOT NULL DEFAULT now(),
  updated_at         timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (capex_id, depreciation_month)
);

CREATE INDEX opex_budget_created_at ON finance.opex_budget (created_at);
CREATE INDEX store_capex_created_at ON finance.store_capex (created_at);
CREATE INDEX depreciation_created_at ON finance.depreciation (created_at);
CREATE TRIGGER opex_budget_touch BEFORE UPDATE ON finance.opex_budget
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER store_capex_touch BEFORE UPDATE ON finance.store_capex
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER depreciation_touch BEFORE UPDATE ON finance.depreciation
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
