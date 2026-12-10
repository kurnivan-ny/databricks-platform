-- Master data (owner: core). pos.stores / pos.products stay as the till copy; the simulator
-- keeps them in sync with mdm.
CREATE SCHEMA IF NOT EXISTS mdm;

CREATE TABLE mdm.suppliers (
  supplier_id    text         PRIMARY KEY,
  supplier_name  text         NOT NULL,
  lead_time_days integer      NOT NULL,
  reliability    numeric(4,3) NOT NULL,  -- simulator knob, not loaded
  created_at     timestamptz  NOT NULL DEFAULT now(),
  updated_at     timestamptz  NOT NULL DEFAULT now()
);

CREATE TABLE mdm.brands (
  brand_id    text        PRIMARY KEY,
  brand_name  text        NOT NULL,
  supplier_id text        NOT NULL REFERENCES mdm.suppliers (supplier_id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE mdm.distribution_centers (
  dc_id              text        PRIMARY KEY,
  dc_name            text        NOT NULL,
  city               text        NOT NULL,
  regions            text[]      NOT NULL,
  capacity_units_day integer     NOT NULL,
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE mdm.transporters (
  transporter_id   text        PRIMARY KEY,
  transporter_name text        NOT NULL,
  cities           text[]      NOT NULL,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE mdm.stores (
  store_id        text        PRIMARY KEY,
  store_name      text        NOT NULL,
  region          text,         -- NULL for the virtual online store (region feeds ABAC filters)
  city            text,
  selling_area_m2 integer     CHECK (selling_area_m2 > 0),  -- NULL for the virtual store
  open_date       date        NOT NULL,
  is_virtual      boolean     NOT NULL DEFAULT false,  -- S900 Online
  dc_id           text        REFERENCES mdm.distribution_centers (dc_id),
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  is_deleted      boolean     NOT NULL DEFAULT false,
  deleted_at      timestamptz
);

CREATE TABLE mdm.products (
  product_id   text          PRIMARY KEY,
  product_name text          NOT NULL,
  category     text          NOT NULL,
  subcategory  text          NOT NULL,
  brand_id     text          NOT NULL REFERENCES mdm.brands (brand_id),
  unit_price   numeric(12,2) NOT NULL,
  unit_cost    numeric(12,2) NOT NULL,
  case_size    integer       NOT NULL CHECK (case_size > 0),
  created_at   timestamptz   NOT NULL DEFAULT now(),
  updated_at   timestamptz   NOT NULL DEFAULT now(),
  is_deleted   boolean       NOT NULL DEFAULT false,
  deleted_at   timestamptz
);

CREATE TABLE mdm.calendar (
  date         date        PRIMARY KEY,
  is_holiday   boolean     NOT NULL,
  holiday_name text,
  retail_week  date        NOT NULL,  -- Monday of the week
  is_peak      boolean     NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX suppliers_updated_at ON mdm.suppliers (updated_at);
CREATE INDEX brands_updated_at ON mdm.brands (updated_at);
CREATE INDEX distribution_centers_updated_at ON mdm.distribution_centers (updated_at);
CREATE INDEX transporters_updated_at ON mdm.transporters (updated_at);
CREATE INDEX mdm_stores_updated_at ON mdm.stores (updated_at);
CREATE INDEX mdm_products_updated_at ON mdm.products (updated_at);
CREATE INDEX calendar_updated_at ON mdm.calendar (updated_at);

SELECT pos.add_touch_triggers('mdm');
