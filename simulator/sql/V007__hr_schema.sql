-- Store and DC staff (owner: store_ops). employees carries PII (full_name, email, phone) and
-- a confidential hourly_rate.
CREATE SCHEMA IF NOT EXISTS hr;

CREATE TABLE hr.employees (
  employee_id text         PRIMARY KEY,
  full_name   text         NOT NULL,
  email       text,
  phone       text,
  location_id text         NOT NULL,  -- a store or a DC
  role        text         NOT NULL,
  contract    text         NOT NULL CHECK (contract IN ('FULL', 'PART')),
  hourly_rate numeric(8,2) NOT NULL,
  hired_at    date         NOT NULL,
  left_at     date,
  created_at  timestamptz  NOT NULL DEFAULT now(),
  updated_at  timestamptz  NOT NULL DEFAULT now()
);

CREATE TABLE hr.shifts (
  shift_id       text         PRIMARY KEY,
  employee_id    text         NOT NULL REFERENCES hr.employees (employee_id),
  location_id    text         NOT NULL,
  work_date      date         NOT NULL,
  planned_start  timestamp    NOT NULL,
  planned_end    timestamp    NOT NULL,
  actual_start   timestamp,
  actual_end     timestamp,
  status         text         NOT NULL CHECK (status IN ('WORKED', 'ABSENT', 'SICK')),
  overtime_hours numeric(4,2) NOT NULL DEFAULT 0,
  created_at     timestamptz  NOT NULL DEFAULT now(),
  updated_at     timestamptz  NOT NULL DEFAULT now()
);

CREATE TABLE hr.trainings (
  training_id  text        PRIMARY KEY,
  employee_id  text        NOT NULL REFERENCES hr.employees (employee_id),
  course       text        NOT NULL,
  completed_at date        NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX employees_updated_at ON hr.employees (updated_at);
CREATE INDEX shifts_updated_at ON hr.shifts (updated_at);
CREATE INDEX shifts_work_date ON hr.shifts (work_date);
CREATE INDEX trainings_created_at ON hr.trainings (created_at);

SELECT pos.add_touch_triggers('hr');
