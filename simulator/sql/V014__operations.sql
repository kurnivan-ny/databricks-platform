-- Phase 12.1 (operations): store audits, safety incidents, NPS, DC capacity and truck loads.
--
--   hr.store_audits        one audit per store, month and audit type (insert-only).
--   hr.safety_incidents    rare incidents at stores and DCs (insert-only).
--   crm.nps_responses      survey answers, about 1.5 % of sales receipts (insert-only).
--   scm.dc_capacity        capacity per DC and month (insert-only).
--   scm.truck_trips        one trip per DC, goods issue day and transporter and vehicle load.
--   scm.truck_trip_stops   the delivery orders (stores) on a trip, in route order.

CREATE TABLE hr.store_audits (
  store_id        text        NOT NULL REFERENCES mdm.stores (store_id),
  audit_month     date        NOT NULL CHECK (audit_month = date_trunc('month', audit_month)::date),
  audit_type      text        NOT NULL CHECK (audit_type IN
    ('STORE_STANDARDS', 'SAFETY_COMPLIANCE', 'CLEANLINESS')),
  audit_date      date        NOT NULL,
  checklist_items integer     NOT NULL CHECK (checklist_items > 0),
  failed_items    integer     NOT NULL CHECK (failed_items >= 0),
  score           integer     NOT NULL CHECK (score BETWEEN 0 AND 100),
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, audit_month, audit_type),
  CHECK (failed_items <= checklist_items)
);

CREATE TABLE hr.safety_incidents (
  incident_id   text         PRIMARY KEY,
  location_type text         NOT NULL CHECK (location_type IN ('STORE', 'DC')),
  location_id   text         NOT NULL,
  incident_date date         NOT NULL,
  incident_type text         NOT NULL CHECK (incident_type IN
    ('SLIP_TRIP_FALL', 'LIFTING_INJURY', 'CUT', 'FORKLIFT_INCIDENT', 'FIRE_ALARM', 'OTHER')),
  severity      text         NOT NULL CHECK (severity IN
    ('NEAR_MISS', 'MINOR', 'MODERATE', 'SEVERE')),
  employee_id   text,        -- hr.employees (no cross-schema foreign key on purpose)
  lost_time_hours numeric(6,1) NOT NULL CHECK (lost_time_hours >= 0),
  created_at    timestamptz  NOT NULL DEFAULT now(),
  updated_at    timestamptz  NOT NULL DEFAULT now()
);

-- customer_id NULL = anonymous respondent. store_id is the selling store (S900 for online
-- orders not fulfilled by a store).
CREATE TABLE crm.nps_responses (
  response_id   text        PRIMARY KEY,
  response_date date        NOT NULL,
  store_id      text        REFERENCES mdm.stores (store_id),
  channel       text        NOT NULL CHECK (channel IN ('STORE', 'ONLINE')),
  txn_id        text        NOT NULL,
  customer_id   text,
  score         integer     NOT NULL CHECK (score BETWEEN 0 AND 10),
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE scm.dc_capacity (
  dc_id              text        NOT NULL REFERENCES mdm.distribution_centers (dc_id),
  capacity_month     date        NOT NULL CHECK (capacity_month = date_trunc('month', capacity_month)::date),
  capacity_units_day integer     NOT NULL CHECK (capacity_units_day > 0),
  pallet_positions   integer     NOT NULL CHECK (pallet_positions > 0),
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (dc_id, capacity_month)
);

-- One trip = the delivery orders of one DC and transporter that leave on the same day (goods
-- issue). loaded_units = the shipped quantities of its stops; fill_rate = loaded / capacity.
CREATE TABLE scm.truck_trips (
  trip_id        text          PRIMARY KEY,
  dc_id          text          NOT NULL REFERENCES mdm.distribution_centers (dc_id),
  trip_date      date          NOT NULL,
  transporter_id text          NOT NULL REFERENCES mdm.transporters (transporter_id),
  vehicle_type   text          NOT NULL CHECK (vehicle_type IN ('VAN', 'TRUCK_4T', 'TRUCK_8T')),
  capacity_units integer       NOT NULL CHECK (capacity_units > 0),
  capacity_m3    numeric(8,2)  NOT NULL CHECK (capacity_m3 > 0),
  loaded_units   integer       NOT NULL CHECK (loaded_units > 0),
  loaded_m3      numeric(8,2)  NOT NULL CHECK (loaded_m3 > 0),
  stops          integer       NOT NULL CHECK (stops > 0),
  distance_km    numeric(8,1)  NOT NULL CHECK (distance_km > 0),  -- round trip from the DC
  fill_rate      numeric(5,4)  NOT NULL CHECK (fill_rate > 0 AND fill_rate <= 1),
  created_at     timestamptz   NOT NULL DEFAULT now(),
  updated_at     timestamptz   NOT NULL DEFAULT now(),
  CHECK (loaded_units <= capacity_units AND loaded_m3 <= capacity_m3)
);

CREATE TABLE scm.truck_trip_stops (
  trip_id      text        NOT NULL REFERENCES scm.truck_trips (trip_id),
  stop_no      integer     NOT NULL CHECK (stop_no > 0),
  do_id        text        NOT NULL UNIQUE REFERENCES scm.delivery_orders (do_id),
  store_id     text        NOT NULL REFERENCES mdm.stores (store_id),
  units_loaded integer     NOT NULL CHECK (units_loaded > 0),
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (trip_id, stop_no)
);

CREATE INDEX store_audits_created_at ON hr.store_audits (created_at);
CREATE INDEX safety_incidents_created_at ON hr.safety_incidents (created_at);
CREATE INDEX nps_responses_created_at ON crm.nps_responses (created_at);
CREATE INDEX dc_capacity_created_at ON scm.dc_capacity (created_at);
CREATE INDEX truck_trips_created_at ON scm.truck_trips (created_at);
CREATE INDEX truck_trip_stops_created_at ON scm.truck_trip_stops (created_at);
CREATE TRIGGER store_audits_touch BEFORE UPDATE ON hr.store_audits
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER safety_incidents_touch BEFORE UPDATE ON hr.safety_incidents
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER nps_responses_touch BEFORE UPDATE ON crm.nps_responses
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER dc_capacity_touch BEFORE UPDATE ON scm.dc_capacity
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER truck_trips_touch BEFORE UPDATE ON scm.truck_trips
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER truck_trip_stops_touch BEFORE UPDATE ON scm.truck_trip_stops
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
