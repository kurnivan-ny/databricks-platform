-- Retail OLTP source (clean migration set for the multi-domain simulator).
--
-- Conventions for every table in every schema (docs/data-contracts.md section 2):
--   * created_at / updated_at timestamptz; updated_at is maintained by the trigger
--     pos.touch_updated_at, so an application can never forget it.
--   * an index on the watermark column the lakehouse reads (created_at for insert-only
--     tables, updated_at for mutable ones).
--   * master data is soft-deleted (is_deleted + deleted_at), never DELETEd.
--   * constraints are loose where a source system is known to be dirty (a receipt may have
--     no store); the lakehouse quality layer catches it.
-- Grants to lakehouse_ro are in the last migration.

CREATE SCHEMA IF NOT EXISTS pos;

CREATE OR REPLACE FUNCTION pos.touch_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at := now();
  RETURN NEW;
END
$$;

-- Adds the touch trigger to every table of a schema (each migration calls it for its schema).
CREATE OR REPLACE FUNCTION pos.add_touch_triggers(target_schema text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE t text;
BEGIN
  FOR t IN SELECT table_name FROM information_schema.tables
           WHERE table_schema = target_schema AND table_type = 'BASE TABLE' LOOP
    EXECUTE format(
      'CREATE TRIGGER %I BEFORE UPDATE ON %I.%I FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at()',
      t || '_touch', target_schema, t);
  END LOOP;
END
$$;

-- Till copy of mdm.stores / mdm.products (foreign keys of transactions).
CREATE TABLE pos.stores (
  store_id        text        PRIMARY KEY,
  store_name      text        NOT NULL,
  region          text,         -- NULL for the virtual online store (region feeds ABAC filters)
  city            text,
  selling_area_m2 integer     CHECK (selling_area_m2 > 0),  -- NULL for the virtual store
  open_date       date        NOT NULL,
  is_virtual      boolean     NOT NULL DEFAULT false,  -- S900 Online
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

CREATE TABLE pos.web_traffic (
  business_date date        NOT NULL,
  source        text        NOT NULL,
  sessions      integer     NOT NULL,
  product_views integer     NOT NULL,
  add_to_cart   integer     NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (business_date, source)
);

-- Receipt headers: insert-only (a return is a new receipt). Online orders are receipts of
-- the virtual store S900 with channel = 'ONLINE'.
CREATE TABLE pos.transactions (
  txn_id           text        PRIMARY KEY,
  store_id         text        REFERENCES pos.stores (store_id),
  business_date    date        NOT NULL,
  txn_ts           timestamp   NOT NULL,
  txn_type         text        NOT NULL CHECK (txn_type IN ('SALE', 'RETURN')),
  original_txn_id  text,
  channel          text        NOT NULL DEFAULT 'STORE' CHECK (channel IN ('STORE', 'ONLINE')),
  customer_id      text,       -- NULL = anonymous (no cross-schema foreign key on purpose)
  fulfillment_type text        CHECK (fulfillment_type IN ('DELIVERY', 'CLICK_COLLECT')),
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE pos.transaction_lines (
  txn_id          text          NOT NULL REFERENCES pos.transactions (txn_id),
  line_no         integer       NOT NULL,
  product_id      text          NOT NULL REFERENCES pos.products (product_id),
  quantity        integer       NOT NULL,
  unit_price      numeric(12,2) NOT NULL,
  discount_amount numeric(12,2) NOT NULL,
  unit_cost       numeric(12,2) NOT NULL,
  promo_id        text,         -- NULL = no promotion
  created_at      timestamptz   NOT NULL DEFAULT now(),
  updated_at      timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (txn_id, line_no)
);

CREATE INDEX stores_updated_at ON pos.stores (updated_at);
CREATE INDEX products_updated_at ON pos.products (updated_at);
CREATE INDEX store_traffic_updated_at ON pos.store_traffic (updated_at);
CREATE INDEX web_traffic_updated_at ON pos.web_traffic (updated_at);
CREATE INDEX transactions_created_at ON pos.transactions (created_at);
CREATE INDEX transaction_lines_created_at ON pos.transaction_lines (created_at);
CREATE INDEX transactions_business_date ON pos.transactions (business_date);

SELECT pos.add_touch_triggers('pos');
