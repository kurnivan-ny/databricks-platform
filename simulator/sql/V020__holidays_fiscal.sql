-- Phase 12.1 (master data): Indonesian retail holidays and the fiscal calendar, both written by
-- the simulator for 2025-01-01 .. 2027-12-31 and read by the lakehouse as the single source of
-- truth (the simulator's own demand effects are derived from the same rows).

-- One row per date and holiday (a date can carry several). Islamic dates after 2026 are
-- approximate (may be a day off). is_store_closed: stores are shut (Idul Fitri days 1 and 2);
-- reduced_hours: shorter trading hours and low traffic.
CREATE TABLE mdm.holidays (
  holiday_date    date        NOT NULL,
  holiday_code    text        NOT NULL,
  holiday_name    text        NOT NULL,
  holiday_type    text        NOT NULL CHECK (holiday_type IN
    ('RELIGIOUS', 'NATIONAL', 'SHOPPING_EVENT', 'SCHOOL')),
  is_store_closed boolean     NOT NULL DEFAULT false,
  reduced_hours   boolean     NOT NULL DEFAULT false,
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (holiday_date, holiday_code),
  CHECK (NOT (is_store_closed AND reduced_hours))
);

-- One row per date. The fiscal year follows the calendar year; weeks are Monday-Sunday with
-- week 1 = the week of 1 January if that is Mon-Thu, else the next week (days at the turn of
-- the year carry the fiscal_week_year of their week; fiscal_year stays the calendar year). 4-5-4: 12 periods, each quarter 4+5+4 weeks; the
-- 53rd week joins period 12. comparable_date_ly = same fiscal week and weekday last fiscal year
-- (364 or 371 days back; NULL in week 53). fiscal_month and fiscal_quarter are calendar based.
CREATE TABLE mdm.fiscal_calendar (
  date                 date        PRIMARY KEY,
  fiscal_year          integer     NOT NULL,
  fiscal_quarter       integer     NOT NULL CHECK (fiscal_quarter BETWEEN 1 AND 4),
  fiscal_month         integer     NOT NULL CHECK (fiscal_month BETWEEN 1 AND 12),
  fiscal_week          integer     NOT NULL CHECK (fiscal_week BETWEEN 1 AND 53),
  fiscal_week_start    date        NOT NULL,
  fiscal_week_end      date        NOT NULL,
  days_in_fiscal_week  integer     NOT NULL,
  fiscal_year_weeks    integer     NOT NULL CHECK (fiscal_year_weeks IN (52, 53)),
  is_53_week_year      boolean     NOT NULL,
  period_454           integer     NOT NULL CHECK (period_454 BETWEEN 1 AND 12),
  quarter_454          integer     NOT NULL CHECK (quarter_454 BETWEEN 1 AND 4),
  period_454_start     date        NOT NULL,
  period_454_end       date        NOT NULL,
  week_of_period_454   integer     NOT NULL CHECK (week_of_period_454 BETWEEN 1 AND 5),
  comparable_date_ly   date,
  weekday              integer     NOT NULL CHECK (weekday BETWEEN 1 AND 7),
  is_weekend           boolean     NOT NULL,
  fiscal_week_year     integer     NOT NULL,  -- year of the fiscal week (weeks, 52/53, 4-5-4)
  created_at           timestamptz NOT NULL DEFAULT now(),
  updated_at           timestamptz NOT NULL DEFAULT now(),
  CHECK (fiscal_week_end = fiscal_week_start + 6),
  CHECK (is_53_week_year = (fiscal_year_weeks = 53))
);

CREATE INDEX holidays_created_at ON mdm.holidays (created_at);
CREATE INDEX fiscal_calendar_created_at ON mdm.fiscal_calendar (created_at);
CREATE TRIGGER holidays_touch BEFORE UPDATE ON mdm.holidays
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();
CREATE TRIGGER fiscal_calendar_touch BEFORE UPDATE ON mdm.fiscal_calendar
  FOR EACH ROW EXECUTE FUNCTION pos.touch_updated_at();

-- Read access of the lakehouse role to the tables added here (same guarded block as V016).
DO $$
DECLARE s text;
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lakehouse_ro') THEN
    FOREACH s IN ARRAY ARRAY['pos', 'mdm', 'merch', 'crm', 'inventory', 'scm', 'hr', 'finance'] LOOP
      EXECUTE format('GRANT USAGE ON SCHEMA %I TO lakehouse_ro', s);
      EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO lakehouse_ro', s);
    END LOOP;
  ELSE
    RAISE WARNING 'role lakehouse_ro does not exist: no grants applied';
  END IF;
END
$$;
