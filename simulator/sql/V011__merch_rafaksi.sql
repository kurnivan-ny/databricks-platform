-- Phase 12.1 (merchandising): rafaksi = supplier compensation for price adjustments tied to
-- promotions, discounts and markdowns.
--
--   merch.promotions.funding_pct   stays the PROMO entitlement (supplier share of a promotion).
--   merch.rafaksi_terms            support share per supplier and claim type (MARKDOWN in use).
--   merch.supplier_claims          one row per claim, a mutable row that moves through
--                                  SUBMITTED -> APPROVED | REJECTED -> SETTLED.
CREATE TABLE merch.rafaksi_terms (
  supplier_id text         NOT NULL REFERENCES mdm.suppliers (supplier_id),
  claim_type  text         NOT NULL CHECK (claim_type IN ('PROMO', 'MARKDOWN')),
  support_pct numeric(5,2) NOT NULL CHECK (support_pct BETWEEN 0 AND 100),
  valid_from  date         NOT NULL,
  valid_to    date         NOT NULL CHECK (valid_to >= valid_from),
  created_at  timestamptz  NOT NULL DEFAULT now(),
  updated_at  timestamptz  NOT NULL DEFAULT now(),
  PRIMARY KEY (supplier_id, claim_type, valid_from)
);

-- PROMO: promo_id is set. MARKDOWN: product_id and price_valid_from (the valid_from of the
-- merch.price_history MARKDOWN row) are set. The period is the month the claim covers.
CREATE TABLE merch.supplier_claims (
  claim_id          text          PRIMARY KEY,
  supplier_id       text          NOT NULL REFERENCES mdm.suppliers (supplier_id),
  claim_type        text          NOT NULL CHECK (claim_type IN ('PROMO', 'MARKDOWN')),
  promo_id          text          REFERENCES merch.promotions (promo_id),
  product_id        text          REFERENCES mdm.products (product_id),
  price_valid_from  date,
  period_start      date          NOT NULL,
  period_end        date          NOT NULL,
  claimed_amount    numeric(14,2) NOT NULL CHECK (claimed_amount >= 0),
  submitted_date    date          NOT NULL,
  status            text          NOT NULL CHECK (status IN
    ('SUBMITTED', 'APPROVED', 'REJECTED', 'SETTLED')),
  approved_amount   numeric(14,2),
  approved_date     date,
  settled_amount    numeric(14,2),
  settled_date      date,
  settlement_method text          CHECK (settlement_method IN ('INVOICE_DEDUCTION', 'CREDIT_NOTE')),
  reject_reason     text          CHECK (reject_reason IN
    ('NOT_IN_AGREEMENT', 'LATE_SUBMISSION', 'DUPLICATE_CLAIM', 'MISSING_PROOF')),
  created_at        timestamptz   NOT NULL DEFAULT now(),
  updated_at        timestamptz   NOT NULL DEFAULT now(),
  CHECK ((claim_type = 'PROMO' AND promo_id IS NOT NULL)
      OR (claim_type = 'MARKDOWN' AND product_id IS NOT NULL AND price_valid_from IS NOT NULL)),
  CHECK (approved_amount IS NULL OR approved_amount <= claimed_amount),
  CHECK (settled_amount IS NULL
         OR (approved_amount IS NOT NULL AND settled_amount <= approved_amount))
);

CREATE INDEX rafaksi_terms_updated_at ON merch.rafaksi_terms (updated_at);
CREATE INDEX supplier_claims_updated_at ON merch.supplier_claims (updated_at);
CREATE TRIGGER rafaksi_terms_touch BEFORE UPDATE ON merch.rafaksi_terms
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER supplier_claims_touch BEFORE UPDATE ON merch.supplier_claims
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
