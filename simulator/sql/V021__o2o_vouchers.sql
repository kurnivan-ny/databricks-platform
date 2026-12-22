-- O2O vouchers: a member receives a voucher in one channel (online campaign or store checkout) and
-- redeems it in either channel. Forward-only: the tables start empty on the day the simulator
-- first runs this version, nothing is backfilled.
--
-- A redemption lowers the receipt it is redeemed on: its discount_amount is part of the
-- discount_amount of that receipt's lines (pos.transaction_lines, promo_id NULL: the retailer
-- funds it, there is no supplier claim), so net sales stay equal to the sum of the lines.

-- Mutable: status moves ACTIVE -> REDEEMED or EXPIRED (the day after expiry_date).
CREATE TABLE crm.vouchers (
  voucher_id        text          PRIMARY KEY,
  customer_id       text          NOT NULL REFERENCES crm.customers (customer_id),
  campaign_id       text          NOT NULL,
  issuing_channel   text          NOT NULL CHECK (issuing_channel IN ('STORE', 'ONLINE')),
  issuing_store_id  text          NOT NULL REFERENCES pos.stores (store_id),
  voucher_type      text          NOT NULL CHECK (voucher_type IN ('FIXED', 'PERCENT')),
  discount_value    numeric(12,2) NOT NULL CHECK (discount_value > 0),  -- amount, or percent
  max_discount      numeric(12,2) CHECK (max_discount > 0),  -- cap of a PERCENT voucher
  min_spend         numeric(12,2) NOT NULL CHECK (min_spend >= 0),
  issue_date        date          NOT NULL,
  issued_at         timestamp     NOT NULL,
  expiry_date       date          NOT NULL,
  status            text          NOT NULL CHECK (status IN ('ACTIVE', 'REDEEMED', 'EXPIRED')),
  created_at        timestamptz   NOT NULL DEFAULT now(),
  updated_at        timestamptz   NOT NULL DEFAULT now(),
  CHECK (expiry_date >= issue_date),
  CHECK (voucher_type = 'PERCENT' OR max_discount IS NULL)
);

-- Insert-only, one row per redeemed voucher. txn_id is the SALE receipt (pos.transactions) the
-- voucher was used on; redemption_channel is that receipt's channel, store_id its store (S900 for
-- an online order the DC delivers).
CREATE TABLE crm.voucher_redemptions (
  voucher_id          text          PRIMARY KEY REFERENCES crm.vouchers (voucher_id),
  txn_id              text          NOT NULL REFERENCES pos.transactions (txn_id),
  business_date       date          NOT NULL,
  redeemed_at         timestamp     NOT NULL,
  redemption_channel  text          NOT NULL CHECK (redemption_channel IN ('STORE', 'ONLINE')),
  store_id            text          NOT NULL REFERENCES pos.stores (store_id),
  discount_amount     numeric(12,2) NOT NULL CHECK (discount_amount > 0),
  created_at          timestamptz   NOT NULL DEFAULT now(),
  updated_at          timestamptz   NOT NULL DEFAULT now()
);

CREATE INDEX vouchers_updated_at ON crm.vouchers (updated_at);
CREATE INDEX voucher_redemptions_created_at ON crm.voucher_redemptions (created_at);
CREATE INDEX vouchers_customer ON crm.vouchers (customer_id, status);
CREATE TRIGGER vouchers_touch BEFORE UPDATE ON crm.vouchers
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER voucher_redemptions_touch BEFORE UPDATE ON crm.voucher_redemptions
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();

-- Read access of the lakehouse role (same guarded block as V016 and V019).
DO $$
DECLARE s text;
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lakehouse_ro') THEN
    FOREACH s IN ARRAY ARRAY['pos', 'mdm', 'merch', 'crm', 'inventory', 'scm', 'hr', 'finance'] LOOP
      EXECUTE format('GRANT USAGE ON SCHEMA %I TO lakehouse_ro', s);
      EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO lakehouse_ro', s);
    END LOOP;
  ELSE
    RAISE WARNING 'role lakehouse_ro does not exist: no grants applied';
  END IF;
END
$$;
