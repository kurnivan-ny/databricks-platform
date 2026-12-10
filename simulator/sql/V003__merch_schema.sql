-- Merchandising (owner: merchandising): prices, promotions, assortment.
CREATE SCHEMA IF NOT EXISTS merch;

CREATE TABLE merch.price_history (
  product_id text          NOT NULL REFERENCES mdm.products (product_id),
  valid_from date          NOT NULL,
  unit_price numeric(12,2) NOT NULL,
  reason     text          NOT NULL CHECK (reason IN ('LIST', 'MARKDOWN')),
  created_at timestamptz   NOT NULL DEFAULT now(),
  updated_at timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (product_id, valid_from)
);

CREATE TABLE merch.promotions (
  promo_id     text         PRIMARY KEY,
  promo_name   text         NOT NULL,
  mechanism    text         NOT NULL CHECK (mechanism IN ('PCT_OFF', 'BUY_X_GET_Y')),
  discount_pct numeric(5,2) NOT NULL,
  start_date   date         NOT NULL,
  end_date     date         NOT NULL,
  funding_pct  numeric(5,2) NOT NULL,  -- supplier share of the discount
  created_at   timestamptz  NOT NULL DEFAULT now(),
  updated_at   timestamptz  NOT NULL DEFAULT now()
);

-- store_id NULL = all stores. item_id = promo:product:store (a key that tolerates NULL).
CREATE TABLE merch.promotion_items (
  item_id    text        PRIMARY KEY,
  promo_id   text        NOT NULL REFERENCES merch.promotions (promo_id),
  product_id text        NOT NULL REFERENCES mdm.products (product_id),
  store_id   text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE merch.assortment (
  store_id    text        NOT NULL REFERENCES mdm.stores (store_id),
  product_id  text        NOT NULL REFERENCES mdm.products (product_id),
  is_listed   boolean     NOT NULL,
  listed_from date,
  delisted_at date,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, product_id)
);

CREATE INDEX price_history_created_at ON merch.price_history (created_at);
CREATE INDEX promotions_updated_at ON merch.promotions (updated_at);
CREATE INDEX promotion_items_created_at ON merch.promotion_items (created_at);
CREATE INDEX assortment_updated_at ON merch.assortment (updated_at);

SELECT pos.add_touch_triggers('merch');
