-- Apply once to existing Docker volumes after a backup.
BEGIN;
CREATE TABLE IF NOT EXISTS purchase_requests (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 telegram_user_id bigint NOT NULL,
 telegram_message_id bigint NOT NULL,
 catalog_product_id uuid NOT NULL REFERENCES catalog_products(id),
 product_name text NOT NULL,
 quantity integer NOT NULL CHECK(quantity > 0),
 unit_price_idr bigint NOT NULL CHECK(unit_price_idr > 0),
 total_idr bigint NOT NULL CHECK(total_idr = quantity * unit_price_idr),
 status text NOT NULL DEFAULT 'QUOTED' CHECK(status IN ('QUOTED','CANCELLED')),
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(telegram_user_id, telegram_message_id)
);
CREATE INDEX IF NOT EXISTS purchase_requests_created_at ON purchase_requests(created_at DESC);
COMMIT;
