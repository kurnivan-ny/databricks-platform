-- POS schema: the operational (OLTP) source the lakehouse ingests over JDBC.
--
-- * Every table has created_at / updated_at. updated_at is maintained by a trigger, so an
--   application can never forget it: incremental (watermark) loads rely on it.
-- * Master data (stores, products) is soft-deleted: is_deleted + deleted_at, never DELETE,
--   so watermark loads see the change.
-- * Constraints are deliberately loose where the source system is known to be dirty:
--   a receipt may have no store (store_id NULL). The lakehouse quality layer catches it.

CREATE SCHEMA IF NOT EXISTS pos;

CREATE OR REPLACE FUNCTION pos.touch_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at := now();
  RETURN NEW;
END
$$;

CREATE TABLE pos.stores (
  store_id        text        PRIMARY KEY,
  store_name      text        NOT NULL,
  region          text        NOT NULL,
  city            text        NOT NULL,
  selling_area_m2 integer     NOT NULL CHECK (selling_area_m2 > 0),
  open_date       date        NOT NULL,
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  is_deleted      boolean     NOT NULL DEFAULT false,
  deleted_at      timestamptz
);

CREATE TABLE pos.products (
  product_id   text          PRIMARY KEY,
  product_name text          NOT NULL,
  category     text          NOT NULL,
  unit_price   numeric(12,2) NOT NULL,
  unit_cost    numeric(12,2) NOT NULL,
  created_at   timestamptz   NOT NULL DEFAULT now(),
  updated_at   timestamptz   NOT NULL DEFAULT now(),
  is_deleted   boolean       NOT NULL DEFAULT false,
  deleted_at   timestamptz
);

-- Door-counter visitors; today's row is updated every tick as the day goes on.
CREATE TABLE pos.store_traffic (
  store_id      text        NOT NULL REFERENCES pos.stores (store_id),
  business_date date        NOT NULL,
  visitors      integer     NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, business_date)
);

-- Receipt headers: insert-only (a return is a new receipt).
CREATE TABLE pos.transactions (
  txn_id          text        PRIMARY KEY,
  store_id        text        REFERENCES pos.stores (store_id),
  business_date   date        NOT NULL,
  txn_ts          timestamp   NOT NULL,
  txn_type        text        NOT NULL CHECK (txn_type IN ('SALE', 'RETURN')),
  original_txn_id text,
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE pos.transaction_lines (
  txn_id          text          NOT NULL REFERENCES pos.transactions (txn_id),
  line_no         integer       NOT NULL,
  product_id      text          NOT NULL REFERENCES pos.products (product_id),
  quantity        integer       NOT NULL,
  unit_price      numeric(12,2) NOT NULL,
  discount_amount numeric(12,2) NOT NULL,
  unit_cost       numeric(12,2) NOT NULL,
  created_at      timestamptz   NOT NULL DEFAULT now(),
  updated_at      timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (txn_id, line_no)
);

CREATE TRIGGER stores_touch BEFORE UPDATE ON pos.stores
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER products_touch BEFORE UPDATE ON pos.products
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER store_traffic_touch BEFORE UPDATE ON pos.store_traffic
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER transactions_touch BEFORE UPDATE ON pos.transactions
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER transaction_lines_touch BEFORE UPDATE ON pos.transaction_lines
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();

-- Watermark reads filter on these columns.
CREATE INDEX stores_updated_at ON pos.stores (updated_at);
CREATE INDEX products_updated_at ON pos.products (updated_at);
CREATE INDEX store_traffic_updated_at ON pos.store_traffic (updated_at);
CREATE INDEX transactions_created_at ON pos.transactions (created_at);
CREATE INDEX transaction_lines_created_at ON pos.transaction_lines (created_at);
CREATE INDEX transactions_business_date ON pos.transactions (business_date);
