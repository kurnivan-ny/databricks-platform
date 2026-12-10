-- Inventory incl. loss prevention (owner: inventory). location_id is a store or a DC.
--
--   stock_movements  insert-only. SALE (< 0) and RETURN (> 0) are ONE row per location,
--                    product and day. OPENING, RECEIPT (store goods receipt of a delivery
--                    order), DC_RECEIPT (supplier goods receipt), DC_ISSUE (goods issue),
--                    SHRINK, DAMAGE and COUNT_ADJ complete the types. Idempotent through
--                    (movement_type, source_ref, location, product).
--   stock_on_hand    current quantity per location and product; updated in place.
--   stock_counts     cycle counts; lost_sales = demand that could not be served (stock 0).
CREATE SCHEMA IF NOT EXISTS inventory;

CREATE TABLE inventory.stock_movements (
  movement_id   bigserial   PRIMARY KEY,
  location_id   text        NOT NULL,
  product_id    text        NOT NULL REFERENCES mdm.products (product_id),
  movement_type text        NOT NULL CHECK (movement_type IN
    ('OPENING', 'SALE', 'RETURN', 'RECEIPT', 'DC_RECEIPT', 'DC_ISSUE', 'SHRINK', 'DAMAGE',
     'COUNT_ADJ')),
  quantity      integer     NOT NULL,
  business_date date        NOT NULL,
  source_ref    text        NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (movement_type, source_ref, location_id, product_id)
);

CREATE TABLE inventory.stock_on_hand (
  location_id        text        NOT NULL,
  product_id         text        NOT NULL REFERENCES mdm.products (product_id),
  quantity           integer     NOT NULL,
  on_order           integer     NOT NULL DEFAULT 0,
  last_movement_date date        NOT NULL,
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (location_id, product_id)
);

CREATE TABLE inventory.stock_counts (
  count_id    text        PRIMARY KEY,
  location_id text        NOT NULL,
  product_id  text        NOT NULL REFERENCES mdm.products (product_id),
  count_date  date        NOT NULL,
  system_qty  integer     NOT NULL,
  counted_qty integer     NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE inventory.lost_sales (
  store_id      text        NOT NULL REFERENCES mdm.stores (store_id),
  product_id    text        NOT NULL REFERENCES mdm.products (product_id),
  business_date date        NOT NULL,
  lost_units    integer     NOT NULL CHECK (lost_units > 0),
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, product_id, business_date)
);

CREATE INDEX stock_movements_created_at ON inventory.stock_movements (created_at);
CREATE INDEX stock_movements_date ON inventory.stock_movements (business_date);
CREATE INDEX stock_on_hand_updated_at ON inventory.stock_on_hand (updated_at);
CREATE INDEX stock_counts_created_at ON inventory.stock_counts (created_at);
CREATE INDEX lost_sales_created_at ON inventory.lost_sales (created_at);

SELECT pos.add_touch_triggers('inventory');
