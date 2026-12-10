-- CRM (owner: crm): members, loyalty ledger, campaigns, customer service.
-- customers carries PII (full_name, email, phone, birth_date): masked in silver by ABAC.
CREATE SCHEMA IF NOT EXISTS crm;

CREATE TABLE crm.customers (
  customer_id       text        PRIMARY KEY,
  full_name         text        NOT NULL,
  email             text,
  phone             text,
  birth_date        date,
  home_store_id     text        REFERENCES mdm.stores (store_id),
  city              text,
  tier              text        NOT NULL CHECK (tier IN ('BASIC', 'SILVER', 'GOLD')),
  joined_at         date        NOT NULL,
  consent_marketing boolean     NOT NULL,
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now(),
  is_deleted        boolean     NOT NULL DEFAULT false,
  deleted_at        timestamptz
);

-- points: + earn, - redeem / expire / reversal of a returned purchase.
CREATE TABLE crm.loyalty_ledger (
  entry_id      text        PRIMARY KEY,
  customer_id   text        NOT NULL REFERENCES crm.customers (customer_id),
  txn_id        text,
  points        integer     NOT NULL,
  entry_type    text        NOT NULL CHECK (entry_type IN ('EARN', 'REDEEM', 'EXPIRE', 'REVERSAL')),
  business_date date        NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE crm.campaigns (
  campaign_id text          PRIMARY KEY,
  name        text          NOT NULL,
  channel     text          NOT NULL CHECK (channel IN ('EMAIL', 'SMS')),
  segment     text          NOT NULL,
  sent_at     timestamp     NOT NULL,
  cost        numeric(12,2) NOT NULL,
  created_at  timestamptz   NOT NULL DEFAULT now(),
  updated_at  timestamptz   NOT NULL DEFAULT now()
);

-- Written when the 7-day response window closes.
CREATE TABLE crm.campaign_responses (
  campaign_id      text        NOT NULL REFERENCES crm.campaigns (campaign_id),
  customer_id      text        NOT NULL REFERENCES crm.customers (customer_id),
  opened           boolean     NOT NULL,
  converted_txn_id text,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (campaign_id, customer_id)
);

CREATE TABLE crm.service_tickets (
  ticket_id   text        PRIMARY KEY,
  customer_id text        REFERENCES crm.customers (customer_id),
  store_id    text        REFERENCES mdm.stores (store_id),
  channel     text        NOT NULL CHECK (channel IN ('STORE', 'ONLINE', 'PHONE')),
  reason      text        NOT NULL CHECK (reason IN ('RETURN', 'COMPLAINT', 'DELIVERY')),
  opened_at   timestamp   NOT NULL,
  resolved_at timestamp,
  csat        integer     CHECK (csat BETWEEN 1 AND 5),
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX customers_updated_at ON crm.customers (updated_at);
CREATE INDEX loyalty_ledger_created_at ON crm.loyalty_ledger (created_at);
CREATE INDEX campaigns_updated_at ON crm.campaigns (updated_at);
CREATE INDEX campaign_responses_created_at ON crm.campaign_responses (created_at);
CREATE INDEX service_tickets_updated_at ON crm.service_tickets (updated_at);

SELECT pos.add_touch_triggers('crm');
