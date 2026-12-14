-- Phase 12.1 (sales): cash over/short per cashier and day, gift cards and store credit.
--
-- Gift card sales are not merchandise sales: they are never pos.transactions rows, only an ISSUE
-- in pos.gift_card_ledger (a liability until redeemed). A redemption is a payment method
-- (GIFT_CARD) of a store receipt; a refund issued as store credit is a STORE_CREDIT card and a
-- RETURN paid as GIFT_CARD.

ALTER TABLE pos.transactions DROP CONSTRAINT IF EXISTS transactions_payment_method_check;
ALTER TABLE pos.transactions ADD CONSTRAINT transactions_payment_method_check
  CHECK (payment_method IN ('CASH', 'DEBIT', 'CREDIT', 'QRIS', 'EWALLET', 'GIFT_CARD'));

-- Insert-only, written once the day is over. One row per store, cashier (hr.employees, no
-- foreign key) and day. cash_sales and cash_refunds are the cashier's CASH receipts and refunds
-- (receipts are attributed to the cashiers on duty); the rows of a store and day add up exactly
-- to the CASH payments in pos.transactions. Online has no cash counts.
CREATE TABLE pos.cash_counts (
  store_id      text          NOT NULL REFERENCES pos.stores (store_id),
  business_date date          NOT NULL,
  cashier_id    text          NOT NULL,
  supervisor_id text,
  opening_float numeric(12,2) NOT NULL,
  cash_sales    numeric(12,2) NOT NULL,
  cash_refunds  numeric(12,2) NOT NULL,
  expected_cash numeric(12,2) NOT NULL,
  counted_cash  numeric(12,2) NOT NULL,
  difference    numeric(12,2) NOT NULL,
  counted_at    timestamp     NOT NULL,
  created_at    timestamptz   NOT NULL DEFAULT now(),
  updated_at    timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, business_date, cashier_id),
  CHECK (expected_cash = opening_float + cash_sales - cash_refunds),
  CHECK (difference = counted_cash - expected_cash)
);

-- Mutable: status moves ACTIVE -> REDEEMED (balance used up) or EXPIRED (balance written off).
CREATE TABLE pos.gift_cards (
  card_id          text          PRIMARY KEY,
  issued_at        timestamp     NOT NULL,
  issuing_store_id text          NOT NULL REFERENCES pos.stores (store_id),
  issuing_channel  text          NOT NULL CHECK (issuing_channel IN ('STORE', 'ONLINE')),
  card_type        text          NOT NULL CHECK (card_type IN ('GIFT_CARD', 'STORE_CREDIT')),
  initial_value    numeric(12,2) NOT NULL CHECK (initial_value > 0),
  expiry_date      date          NOT NULL,
  status           text          NOT NULL CHECK (status IN ('ACTIVE', 'REDEEMED', 'EXPIRED')),
  created_at       timestamptz   NOT NULL DEFAULT now(),
  updated_at       timestamptz   NOT NULL DEFAULT now()
);

-- Insert-only. amount is signed: ISSUE > 0, REDEEM and EXPIRE < 0, ADJUST either. The balance of
-- a card (the sum of its entries) is never negative. txn_id: the receipt redeemed against, or
-- the refund receipt a STORE_CREDIT card was issued for.
CREATE TABLE pos.gift_card_ledger (
  entry_id   text          PRIMARY KEY,
  card_id    text          NOT NULL REFERENCES pos.gift_cards (card_id),
  entry_date date          NOT NULL,
  entry_type text          NOT NULL CHECK (entry_type IN ('ISSUE', 'REDEEM', 'EXPIRE', 'ADJUST')),
  amount     numeric(12,2) NOT NULL,
  txn_id     text,
  created_at timestamptz   NOT NULL DEFAULT now(),
  updated_at timestamptz   NOT NULL DEFAULT now(),
  CHECK ((entry_type = 'ISSUE' AND amount > 0) OR (entry_type IN ('REDEEM', 'EXPIRE') AND amount < 0)
         OR entry_type = 'ADJUST')
);

CREATE INDEX cash_counts_created_at ON pos.cash_counts (created_at);
CREATE INDEX gift_cards_updated_at ON pos.gift_cards (updated_at);
CREATE INDEX gift_card_ledger_created_at ON pos.gift_card_ledger (created_at);
CREATE TRIGGER cash_counts_touch BEFORE UPDATE ON pos.cash_counts
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER gift_cards_touch BEFORE UPDATE ON pos.gift_cards
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER gift_card_ledger_touch BEFORE UPDATE ON pos.gift_card_ledger
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();

-- Read access of the lakehouse role to the tables added in V017-V019 (same guarded block as V016).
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
