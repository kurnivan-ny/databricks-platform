-- Phase 12.1 (inventory): perishables, scrap and near-expiry checks.
--
--   mdm.products.shelf_life_days   NULL = does not expire.
--   mdm.brands.is_own_brand        private-label flag (merchandising).
--   inventory.stock_movements      new movement type SCRAP (expired goods thrown away, < 0).
--   inventory.expiry_checks        weekly near-expiry check per location and perishable product.
-- Existing migrations are never edited: the movement type CHECK is replaced here.

ALTER TABLE mdm.products ADD COLUMN shelf_life_days integer CHECK (shelf_life_days > 0);
ALTER TABLE mdm.brands ADD COLUMN is_own_brand boolean NOT NULL DEFAULT false;

ALTER TABLE inventory.stock_movements DROP CONSTRAINT IF EXISTS stock_movements_movement_type_check;
ALTER TABLE inventory.stock_movements ADD CONSTRAINT stock_movements_movement_type_check
  CHECK (movement_type IN
    ('OPENING', 'SALE', 'RETURN', 'RECEIPT', 'DC_RECEIPT', 'DC_ISSUE', 'SHRINK', 'DAMAGE',
     'COUNT_ADJ', 'SCRAP'));

-- Insert-only. One row per check date (a Monday), location (store or DC) and perishable
-- product that has stock; units_expiring_30d includes units_expiring_7d.
CREATE TABLE inventory.expiry_checks (
  location_type        text        NOT NULL CHECK (location_type IN ('STORE', 'DC')),
  location_id          text        NOT NULL,
  product_id           text        NOT NULL REFERENCES mdm.products (product_id),
  check_date           date        NOT NULL,
  units_expiring_7d    integer     NOT NULL CHECK (units_expiring_7d >= 0),
  units_expiring_30d   integer     NOT NULL CHECK (units_expiring_30d >= units_expiring_7d),
  earliest_expiry_date date        NOT NULL,
  created_at           timestamptz NOT NULL DEFAULT now(),
  updated_at           timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (location_id, product_id, check_date)
);

CREATE INDEX expiry_checks_created_at ON inventory.expiry_checks (created_at);
CREATE TRIGGER expiry_checks_touch BEFORE UPDATE ON inventory.expiry_checks
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
