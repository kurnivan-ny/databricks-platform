-- Phase 12.1 (online-to-offline): buy online return in store (BORIS), click and collect orders
-- never collected, and endless aisle (store staff order for the customer when the shelf is empty).
--
--   pos.transactions.order_origin          ONLINE SALE rows: WEB, APP or ENDLESS_AISLE.
--   pos.transactions.ordering_store_id     ENDLESS_AISLE only: the store that placed the order.
--   pos.transactions.ordering_employee_id  ENDLESS_AISLE only: hr.employees (no foreign key).
--   pos.transactions.return_channel        RETURN rows: IN_STORE (store sale returned in store),
--                                          BORIS (online order returned at a store),
--                                          COURIER (online order returned by courier),
--                                          NOT_COLLECTED (click and collect order never picked up:
--                                          the sale is reversed at the pickup deadline).
--   inventory.lost_sales.saved_units       lost_units + saved_units = the original unmet demand.
-- All new columns are NULL on rows written before this migration.

ALTER TABLE pos.transactions ADD COLUMN order_origin text
  CHECK (order_origin IN ('WEB', 'APP', 'ENDLESS_AISLE'));
ALTER TABLE pos.transactions ADD COLUMN ordering_store_id text REFERENCES pos.stores (store_id);
ALTER TABLE pos.transactions ADD COLUMN ordering_employee_id text;
ALTER TABLE pos.transactions ADD COLUMN return_channel text
  CHECK (return_channel IN ('IN_STORE', 'BORIS', 'COURIER', 'NOT_COLLECTED'));
ALTER TABLE pos.transactions ADD CONSTRAINT transactions_o2o_consistent CHECK (
  (order_origin IS NULL OR (channel = 'ONLINE' AND txn_type = 'SALE'))
  AND (return_channel IS NULL OR txn_type = 'RETURN')
  AND ((ordering_store_id IS NULL AND ordering_employee_id IS NULL)
       OR order_origin = 'ENDLESS_AISLE'));

ALTER TABLE inventory.lost_sales ADD COLUMN saved_units integer NOT NULL DEFAULT 0
  CHECK (saved_units >= 0);
-- lost_units stays above 0: at least one unit of the unmet demand is never saved.
