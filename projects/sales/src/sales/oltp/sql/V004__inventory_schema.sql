-- Back office: store inventory, kept by the simulator from the POS sales
-- (sales.oltp.backoffice). Read by the inventory project (lakehouse_ro, read-only).
--
--   stock_movements  one row per stock change: OPENING stock, weekly supplier RECEIPT,
--                    SALE (quantity < 0) and RETURN (quantity > 0) per POS line.
--                    Insert-only, idempotent through (movement_type, source_ref).
--   stock_on_hand    current quantity per store and product (sum of movements); updated
--                    in place when it changes, so updated_at drives incremental loads.
CREATE SCHEMA IF NOT EXISTS inventory;

CREATE TABLE inventory.stock_movements (
  movement_id   bigserial   PRIMARY KEY,
  store_id      text        NOT NULL REFERENCES pos.stores (store_id),
  product_id    text        NOT NULL REFERENCES pos.products (product_id),
  movement_type text        NOT NULL CHECK (movement_type IN ('OPENING', 'RECEIPT', 'SALE', 'RETURN')),
  quantity      integer     NOT NULL,
  business_date date        NOT NULL,
  source_ref    text        NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (movement_type, source_ref)
);

CREATE TABLE inventory.stock_on_hand (
  store_id           text        NOT NULL REFERENCES pos.stores (store_id),
  product_id         text        NOT NULL REFERENCES pos.products (product_id),
  quantity           integer     NOT NULL,
  last_movement_date date        NOT NULL,
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, product_id)
);

CREATE TRIGGER stock_movements_touch BEFORE UPDATE ON inventory.stock_movements
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER stock_on_hand_touch BEFORE UPDATE ON inventory.stock_on_hand
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();

CREATE INDEX stock_movements_created_at ON inventory.stock_movements (created_at);
CREATE INDEX stock_movements_date ON inventory.stock_movements (movement_type, business_date);
CREATE INDEX stock_on_hand_updated_at ON inventory.stock_on_hand (updated_at);

GRANT USAGE ON SCHEMA inventory TO lakehouse_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA inventory TO lakehouse_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA inventory GRANT SELECT ON TABLES TO lakehouse_ro;
