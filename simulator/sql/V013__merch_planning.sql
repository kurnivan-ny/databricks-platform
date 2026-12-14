-- Phase 12.1 (merchandising): competitor price checks and the open-to-buy plan.
--
--   merch.competitor_prices  weekly shelf price per product at three fictional competitors.
--   merch.otb_plan           monthly open-to-buy budget at cost per category; actual purchases
--                            come from scm.po_lines (po_qty x product cost).
CREATE TABLE merch.competitor_prices (
  price_week       date          NOT NULL CHECK (extract(isodow FROM price_week) = 1),  -- Monday
  product_id       text          NOT NULL REFERENCES mdm.products (product_id),
  competitor       text          NOT NULL CHECK (competitor IN
    ('Competitor A', 'Competitor B', 'Competitor C')),
  competitor_price numeric(12,2) NOT NULL CHECK (competitor_price > 0),
  created_at       timestamptz   NOT NULL DEFAULT now(),
  updated_at       timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (price_week, product_id, competitor)
);

CREATE TABLE merch.otb_plan (
  category        text          NOT NULL,
  plan_month      date          NOT NULL CHECK (plan_month = date_trunc('month', plan_month)::date),
  otb_budget_cost numeric(14,2) NOT NULL CHECK (otb_budget_cost >= 0),
  created_at      timestamptz   NOT NULL DEFAULT now(),
  updated_at      timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (category, plan_month)
);

CREATE INDEX competitor_prices_created_at ON merch.competitor_prices (created_at);
CREATE INDEX otb_plan_created_at ON merch.otb_plan (created_at);
CREATE TRIGGER competitor_prices_touch BEFORE UPDATE ON merch.competitor_prices
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER otb_plan_touch BEFORE UPDATE ON merch.otb_plan
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
