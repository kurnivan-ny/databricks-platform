-- Phase 12.1 (sales): payment method on receipts, voids, the web funnel per device and source,
-- and cancelled online orders (a cancelled order is never a receipt, so it is never sold or
-- fulfilled).

-- NULL on receipts written before this migration.
ALTER TABLE pos.transactions ADD COLUMN payment_method text
  CHECK (payment_method IN ('CASH', 'DEBIT', 'CREDIT', 'QRIS', 'EWALLET'));
ALTER TABLE pos.transactions ADD CONSTRAINT transactions_online_not_cash
  CHECK (NOT (channel = 'ONLINE' AND payment_method = 'CASH'));

-- Insert-only till exceptions. amount is 0 for NO_SALE (drawer opened without a sale).
CREATE TABLE pos.voids (
  void_id       text          PRIMARY KEY,
  store_id      text          NOT NULL REFERENCES pos.stores (store_id),
  business_date date          NOT NULL,
  void_ts       timestamp     NOT NULL,
  void_type     text          NOT NULL CHECK (void_type IN
    ('LINE_VOID', 'RECEIPT_CANCEL', 'NO_SALE', 'REFUND_NO_RECEIPT')),
  employee_id   text          NOT NULL,  -- hr.employees (no cross-schema foreign key on purpose)
  product_id    text          REFERENCES pos.products (product_id),
  amount        numeric(12,2) NOT NULL CHECK (amount >= 0),
  created_at    timestamptz   NOT NULL DEFAULT now(),
  updated_at    timestamptz   NOT NULL DEFAULT now()
);

-- Written once the day is over. orders = orders placed (completed + cancelled); completed
-- orders are the ONLINE SALE receipts of the day, cancelled ones are in
-- pos.online_order_cancellations. Sessions, views and add-to-cart add up to pos.web_traffic.
CREATE TABLE pos.web_sessions_day (
  business_date      date        NOT NULL,
  device             text        NOT NULL CHECK (device IN ('MOBILE', 'DESKTOP', 'TABLET')),
  source             text        NOT NULL,
  sessions           integer     NOT NULL,
  product_views      integer     NOT NULL,
  add_to_cart        integer     NOT NULL,
  checkouts_started  integer     NOT NULL,
  orders             integer     NOT NULL,
  cancelled_orders   integer     NOT NULL,
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (business_date, device, source),
  CHECK (add_to_cart >= checkouts_started AND checkouts_started >= orders
         AND orders >= cancelled_orders)
);

-- order_id has the numbering of online receipts (WEB-yyyymmdd-Snnnnn) but is never a
-- pos.transactions row. order_value is the value of the basket the customer wanted.
CREATE TABLE pos.online_order_cancellations (
  order_id         text          PRIMARY KEY,
  store_id         text          NOT NULL REFERENCES pos.stores (store_id),
  business_date    date          NOT NULL,
  ordered_at       timestamp     NOT NULL,
  cancelled_at     timestamp     NOT NULL,
  reason           text          NOT NULL CHECK (reason IN
    ('CUSTOMER', 'OUT_OF_STOCK', 'PAYMENT_FAILED')),
  customer_id      text,
  fulfillment_type text          NOT NULL CHECK (fulfillment_type IN ('DELIVERY', 'CLICK_COLLECT')),
  payment_method   text          NOT NULL CHECK (payment_method IN
    ('DEBIT', 'CREDIT', 'QRIS', 'EWALLET')),
  units            integer       NOT NULL,
  order_value      numeric(12,2) NOT NULL,
  created_at       timestamptz   NOT NULL DEFAULT now(),
  updated_at       timestamptz   NOT NULL DEFAULT now()
);

CREATE INDEX voids_created_at ON pos.voids (created_at);
CREATE INDEX web_sessions_day_created_at ON pos.web_sessions_day (created_at);
CREATE INDEX online_order_cancellations_created_at ON pos.online_order_cancellations (created_at);
CREATE TRIGGER voids_touch BEFORE UPDATE ON pos.voids
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER web_sessions_day_touch BEFORE UPDATE ON pos.web_sessions_day
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER online_order_cancellations_touch BEFORE UPDATE ON pos.online_order_cancellations
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
