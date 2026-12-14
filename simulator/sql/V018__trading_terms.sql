-- Phase 12.1 (merchandising): consignment vs outright purchase and supplier back margin.
--
-- Consignment (konsinyasi): the supplier owns the stock until it is sold, the retailer earns a
-- commission. pos.transaction_lines.unit_cost of a consignment line is the price paid x (1 -
-- commission), so COGS = sales x (1 - commission). Outright (beli putus): the retailer owns the
-- stock and unit_cost is the purchase cost.

-- Versioned per product: valid_to is NULL on the current row. commission_pct only for CONSIGNMENT.
CREATE TABLE merch.product_terms (
  product_id     text         NOT NULL REFERENCES mdm.products (product_id),
  purchase_type  text         NOT NULL CHECK (purchase_type IN ('OUTRIGHT', 'CONSIGNMENT')),
  commission_pct numeric(5,2) CHECK (commission_pct > 0 AND commission_pct < 100),
  valid_from     date         NOT NULL,
  valid_to       date,
  created_at     timestamptz  NOT NULL DEFAULT now(),
  updated_at     timestamptz  NOT NULL DEFAULT now(),
  PRIMARY KEY (product_id, valid_from),
  CHECK ((purchase_type = 'CONSIGNMENT') = (commission_pct IS NOT NULL)),
  CHECK (valid_to IS NULL OR valid_to >= valid_from)
);

-- Agreed back-margin rates per supplier and year. The rebate applies to the purchases at cost
-- of a quarter above rebate_threshold.
CREATE TABLE merch.supplier_terms (
  supplier_id           text          NOT NULL REFERENCES mdm.suppliers (supplier_id),
  year                  integer       NOT NULL,
  listing_fee_per_sku   numeric(12,2) NOT NULL,
  display_fee_per_promo numeric(12,2) NOT NULL,
  rebate_threshold      numeric(14,2) NOT NULL,
  rebate_pct            numeric(5,2)  NOT NULL,
  created_at            timestamptz   NOT NULL DEFAULT now(),
  updated_at            timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (supplier_id, year)
);

-- Back margin outside the selling margin (rafaksi is in merch.supplier_claims, never here).
-- amount = basis_amount x rate for LISTING_FEE (basis: new SKUs, rate: fee per SKU), DISPLAY_FEE
-- (basis: promotion displays) and VOLUME_REBATE (basis: quarterly purchases at cost above the
-- threshold, rate: rebate as a fraction). Mutable: INVOICED until settled.
CREATE TABLE merch.supplier_income (
  income_id         text          PRIMARY KEY,
  supplier_id       text          NOT NULL REFERENCES mdm.suppliers (supplier_id),
  income_type       text          NOT NULL CHECK (income_type IN
    ('LISTING_FEE', 'DISPLAY_FEE', 'VOLUME_REBATE')),
  period_start      date          NOT NULL,
  period_end        date          NOT NULL,
  basis_amount      numeric(14,2) NOT NULL CHECK (basis_amount >= 0),
  rate              numeric(12,4) NOT NULL CHECK (rate >= 0),
  amount            numeric(14,2) NOT NULL CHECK (amount >= 0),
  invoiced_date     date          NOT NULL,
  status            text          NOT NULL CHECK (status IN ('INVOICED', 'SETTLED')),
  settled_date      date,
  settlement_method text          CHECK (settlement_method IN ('INVOICE_DEDUCTION', 'CREDIT_NOTE')),
  created_at        timestamptz   NOT NULL DEFAULT now(),
  updated_at        timestamptz   NOT NULL DEFAULT now(),
  CHECK (period_end >= period_start),
  CHECK ((status = 'SETTLED') = (settled_date IS NOT NULL AND settlement_method IS NOT NULL))
);

-- Shrink, damage and scrap of consignment products are charged back to the supplier: one row
-- per day, product and movement type, valued at the consignment unit cost. Insert-only.
CREATE TABLE inventory.consignment_chargebacks (
  business_date date          NOT NULL,
  supplier_id   text          NOT NULL REFERENCES mdm.suppliers (supplier_id),
  product_id    text          NOT NULL REFERENCES mdm.products (product_id),
  movement_type text          NOT NULL CHECK (movement_type IN ('SHRINK', 'DAMAGE', 'SCRAP')),
  units         integer       NOT NULL CHECK (units > 0),
  amount        numeric(12,2) NOT NULL CHECK (amount >= 0),
  created_at    timestamptz   NOT NULL DEFAULT now(),
  updated_at    timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (business_date, product_id, movement_type)
);

-- Purchase order lines of consignment products carry no cost exposure.
ALTER TABLE scm.po_lines ADD COLUMN purchase_type text NOT NULL DEFAULT 'OUTRIGHT'
  CHECK (purchase_type IN ('OUTRIGHT', 'CONSIGNMENT'));

CREATE INDEX product_terms_created_at ON merch.product_terms (created_at);
CREATE INDEX supplier_terms_created_at ON merch.supplier_terms (created_at);
CREATE INDEX supplier_income_updated_at ON merch.supplier_income (updated_at);
CREATE INDEX consignment_chargebacks_created_at ON inventory.consignment_chargebacks (created_at);
CREATE TRIGGER product_terms_touch BEFORE UPDATE ON merch.product_terms
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER supplier_terms_touch BEFORE UPDATE ON merch.supplier_terms
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER supplier_income_touch BEFORE UPDATE ON merch.supplier_income
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER consignment_chargebacks_touch BEFORE UPDATE ON inventory.consignment_chargebacks
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
