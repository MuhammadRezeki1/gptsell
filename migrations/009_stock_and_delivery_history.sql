BEGIN;
ALTER TABLE source_products ADD COLUMN IF NOT EXISTS supplier_stock integer CHECK(supplier_stock >= 0);
UPDATE source_products SET supplier_stock=last_stock WHERE supplier_stock IS NULL AND last_stock IS NOT NULL;
ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS stock_debited boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS purchase_delivery_events (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 purchase_request_id uuid NOT NULL REFERENCES purchase_requests(id),
 revision integer NOT NULL CHECK(revision > 0),
 recipient_telegram_id bigint NOT NULL,
 telegram_message_id bigint NOT NULL,
 credentials_encrypted bytea NOT NULL,
 message_encrypted bytea NOT NULL,
 sent_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(purchase_request_id,revision),
 UNIQUE(purchase_request_id,telegram_message_id)
);
ALTER TABLE purchase_delivery_events ALTER COLUMN sent_at SET DEFAULT clock_timestamp();
CREATE INDEX IF NOT EXISTS purchase_delivery_events_request_time
 ON purchase_delivery_events(purchase_request_id,sent_at DESC);
COMMIT;
