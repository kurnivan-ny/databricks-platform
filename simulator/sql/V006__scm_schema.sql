-- Supply chain (owner: scm): supplier POs and DC inbound, DC outbound (STO / DO), transport
-- and POD, e-commerce fulfilment, DC productivity. Filled by simulator steps 7-11 (part B).
-- Business timestamps are named *_at; a row's own insert time is created_at, so the creation
-- time of a PO or STO is `ordered_at` (the contract lists it as created_at).
CREATE SCHEMA IF NOT EXISTS scm;

CREATE TABLE scm.sla (
  process      text        NOT NULL,
  step         integer     NOT NULL,
  target_hours numeric     NOT NULL,
  valid_from   date        NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (process, step)
);

CREATE TABLE scm.targets (
  dc_id           text          NOT NULL REFERENCES mdm.distribution_centers (dc_id),
  brand_id        text          NOT NULL REFERENCES mdm.brands (brand_id),
  month           date          NOT NULL,
  target_qty      integer       NOT NULL,
  output_per_hour numeric       NOT NULL,
  budget          numeric(14,2) NOT NULL,
  capacity_units  integer       NOT NULL,
  created_at      timestamptz   NOT NULL DEFAULT now(),
  updated_at      timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (dc_id, brand_id, month)
);

CREATE TABLE scm.purchase_orders (
  po_id       text        PRIMARY KEY,
  supplier_id text        NOT NULL REFERENCES mdm.suppliers (supplier_id),
  dc_id       text        NOT NULL REFERENCES mdm.distribution_centers (dc_id),
  ordered_at  timestamp   NOT NULL,
  released_at timestamp,
  expected_at timestamp,
  status      text        NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE scm.po_lines (
  po_id        text        NOT NULL REFERENCES scm.purchase_orders (po_id),
  line_no      integer     NOT NULL,
  product_id   text        NOT NULL REFERENCES mdm.products (product_id),
  po_qty       integer     NOT NULL,
  checked_qty  integer,
  received_qty integer,
  gr_at        timestamp,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (po_id, line_no)
);

CREATE TABLE scm.inbound_events (
  event_id   text        PRIMARY KEY,
  po_id      text        NOT NULL REFERENCES scm.purchase_orders (po_id),
  step       integer     NOT NULL CHECK (step BETWEEN 1 AND 8),
  event_ts   timestamp   NOT NULL,
  qty        integer,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE scm.store_orders (
  sto_id     text        PRIMARY KEY,
  store_id   text        NOT NULL REFERENCES mdm.stores (store_id),
  dc_id      text        NOT NULL REFERENCES mdm.distribution_centers (dc_id),
  ordered_at timestamp   NOT NULL,
  reason     text        NOT NULL CHECK (reason IN ('REPLENISH', 'ONLINE')),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE scm.delivery_orders (
  do_id          text          PRIMARY KEY,
  sto_id         text          NOT NULL REFERENCES scm.store_orders (sto_id),
  transporter_id text          REFERENCES mdm.transporters (transporter_id),
  eta            timestamp,
  ata            timestamp,
  gi_at          timestamp,
  store_gr_at    timestamp,
  pod_back_at    timestamp,
  status         text          NOT NULL CHECK (status IN
    ('OPEN', 'GI', 'IN_TRANSIT', 'PENDING_GR', 'PENDING_POD', 'COMPLETED')),
  transport_cost numeric(12,2),
  created_at     timestamptz   NOT NULL DEFAULT now(),
  updated_at     timestamptz   NOT NULL DEFAULT now()
);

CREATE TABLE scm.do_lines (
  do_id        text        NOT NULL REFERENCES scm.delivery_orders (do_id),
  line_no      integer     NOT NULL,
  product_id   text        NOT NULL REFERENCES mdm.products (product_id),
  ordered_qty  integer     NOT NULL,
  picked_qty   integer,
  shipped_qty  integer,
  received_qty integer,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (do_id, line_no)
);

CREATE TABLE scm.outbound_events (
  event_id   text        PRIMARY KEY,
  do_id      text        NOT NULL REFERENCES scm.delivery_orders (do_id),
  step       integer     NOT NULL CHECK (step BETWEEN 1 AND 11),
  event_ts   timestamp   NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- order_id = pos.transactions.txn_id of the online order.
CREATE TABLE scm.fulfillment_orders (
  order_id       text        PRIMARY KEY,
  fulfilled_from text        NOT NULL,  -- a DC id or a store id
  promised_at    timestamp,
  picked_at      timestamp,
  shipped_at     timestamp,
  delivered_at   timestamp,
  status         text        NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE scm.store_feedback (
  feedback_id text        PRIMARY KEY,
  do_id       text        NOT NULL REFERENCES scm.delivery_orders (do_id),
  product_id  text        NOT NULL REFERENCES mdm.products (product_id),
  type        text        NOT NULL CHECK (type IN ('SHORTAGE', 'MISMATCH', 'OVER', 'DAMAGED')),
  qty         integer     NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE scm.manpower_shifts (
  dc_id      text          NOT NULL REFERENCES mdm.distribution_centers (dc_id),
  work_date  date          NOT NULL,
  area       text          NOT NULL CHECK (area IN ('INBOUND', 'OUTBOUND')),
  brand_id   text          NOT NULL REFERENCES mdm.brands (brand_id),
  hours      numeric       NOT NULL,
  output_qty integer       NOT NULL,
  cost       numeric(12,2) NOT NULL,
  created_at timestamptz   NOT NULL DEFAULT now(),
  updated_at timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (dc_id, work_date, area, brand_id)
);

CREATE INDEX sla_updated_at ON scm.sla (updated_at);
CREATE INDEX targets_updated_at ON scm.targets (updated_at);
CREATE INDEX purchase_orders_updated_at ON scm.purchase_orders (updated_at);
CREATE INDEX po_lines_updated_at ON scm.po_lines (updated_at);
CREATE INDEX inbound_events_created_at ON scm.inbound_events (created_at);
CREATE INDEX store_orders_updated_at ON scm.store_orders (updated_at);
CREATE INDEX delivery_orders_updated_at ON scm.delivery_orders (updated_at);
CREATE INDEX do_lines_updated_at ON scm.do_lines (updated_at);
CREATE INDEX outbound_events_created_at ON scm.outbound_events (created_at);
CREATE INDEX fulfillment_orders_updated_at ON scm.fulfillment_orders (updated_at);
CREATE INDEX store_feedback_created_at ON scm.store_feedback (created_at);
CREATE INDEX manpower_shifts_created_at ON scm.manpower_shifts (created_at);

SELECT pos.add_touch_triggers('scm');
